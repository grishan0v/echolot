"""Trace collection: N repeats of one scenario on a device.

A separate module because this is the only part of echolot that touches the
outside world: adb, the device, launching the app. Everything else is a pure
function of a trace file.

Repeats are not decoration. A single run cannot tell a regression from a random
spike: on a live cold start the spread between iterations reaches tens of
percent. Thresholds are calibrated from repeats and the report is aggregated
over repeats; without them both are guessing.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from . import files, orphans, recording, sandbox
from . import when as when_mod
from .config import FLAG, INTEGER, NUMBER, SHAPES, TEXT, TEXTS, Key, key

if TYPE_CHECKING:
    from .screen import Screen

# Default atrace categories. sched in ftrace_events is mandatory: without it
# there is no thread_state, so runnable_starvation, uninstrumented_cpu and
# io_wait go silent, anr_risk keeps only its slice source, and the clock
# weighting in environment.sql loses its input.
#
# `aidl` is the one that names a binder call's method: the server writes
# `AIDL::java::IPackageManager::getPackageInfo::server` inside its reply, and
# `binder_txn` puts the method beside the process that answered (#1024).
# Without it the row says `to system_server 85%` and leaves the reader to
# guess which of its methods. It writes a slice around every AIDL call in
# every process that makes or answers one, so its volume follows the
# device's traffic rather than the app's. Measured on an SM-F711B (Android
# 15) with a large app, 10 recordings a side: a 12 s cold start held
# 1954–2875 AIDL slices, about 100 of them in the app's process, and grew
# from 6.3–6.5 to 6.7–7.0 MB, 5.0% to 5.3–5.6% of the 128 MB buffer; the method
# came with 350 of the app's 443 synchronous calls, against none. One repeat
# the device spent waking its background apps held 25,052, 21% of the
# buffer. A 40 s list scroll held about 9,400, 2,827 of them in the app, and
# went from 80.1% to 80.7% of the buffer; the method came with 75 of 75.
# Nothing overran or was dropped, and no row moved beyond what two sets of
# the same build move by. What it does change is said in recording.py
# (`READ_BY`): a native client in the app writes a slice of its own around
# the call, which takes the self time of the slice the call sits in.
DEFAULT_CATEGORIES = [
    "am", "wm", "gfx", "view", "dalvik", "binder_driver", "res", "database", "aidl",
]

# Perfetto reads this as protobuf text format. Braces are doubled because the
# same string goes through str.format; nothing else about it is Python.
#
# `android.surfaceflinger.frametimeline` is SurfaceFlinger's own record of
# every frame — the deadline it was given, what it actually took, and why it
# missed — and it is the only source frame_jank has. Android 12 and up; on
# anything older the data source does not exist, perfetto records the rest
# without complaining, and the detector stays silent.
#
# `linux.system_info` writes one packet at the head of the recording: each
# core with the frequencies it can run at and, where the kernel says, its
# capacity. trace_processor groups the cores into clusters by those and
# calls them little, medium and big (`android_cpu_cluster_mapping`), and
# that is how `environment.cores` says which cores the app's threads ran on
# (#1022). A recording without it reads every core as one unknown kind:
# a list scroll that ran 89–92% of the app's CPU time on a phone's single
# 2.84 GHz core and a tab switch that ran 92–94% of it on the 2.42 GHz
# cluster came out at the same 1630–1778 MHz mean clock. A device whose
# tracing service has no such source records the rest, as above.
#
# `compact_sched` records `sched_switch` and `sched_waking` in ftrace's
# compact form. That form keeps the kernel's flags with each wakeup
# (`waking_common_flags`), and trace_processor reads them as `irq_context`:
# whether the wakeup came from an interrupt. The critical path needs that
# (#1336, critical.py). The kernel records an interrupt's wakeup as the
# thread that was on the CPU, and without the flags the path guesses which
# wakeups were interrupts. The full form keeps no flags. A tracing service
# older than the field writes the compact form without them, and
# trace_processor then reads every wakeup's `irq_context` as 0, never 1.
# critical.py tells the two apart. Measured on two phones, 10 s each: an
# SM-A515F (Android 13, perfetto v25) wrote the compact form with no flags,
# and the trace came out at 1.0 MB against 3.4 MB in the full form. A
# Macrobenchmark recording on an SM-F711B (Android 15, perfetto v46), whose
# config turns it on, had flags on all 101,229 wakeups and 36,710
# interrupts among them.
#
# Comments do not go in the template. Text format spells them `#`, and a
# config that fails to parse on the device turns every capture into a puzzle
# for the sake of a sentence that reads better here.
TRACE_CONFIG = """\
buffers: {{ size_kb: {buffer_kb} fill_policy: DISCARD }}
{perf_buffer}data_sources: {{
  config {{
    name: "linux.ftrace"
    ftrace_config {{
      compact_sched {{ enabled: true }}
      ftrace_events: "sched/sched_switch"
      ftrace_events: "sched/sched_waking"
      ftrace_events: "sched/sched_process_exit"
      ftrace_events: "sched/sched_process_free"
      ftrace_events: "task/task_newtask"
      ftrace_events: "task/task_rename"
{environment}{categories}
      atrace_apps: "{package}"
    }}
  }}
}}
data_sources: {{
  config {{
    name: "linux.process_stats"
    process_stats_config {{ scan_all_processes_on_start: true }}
  }}
}}
data_sources: {{
  config {{
    name: "android.surfaceflinger.frametimeline"
  }}
}}
data_sources: {{
  config {{
    name: "linux.system_info"
  }}
}}{sys_stats}{perf}
duration_ms: {duration_ms}
"""

# Platform state: the four events that say what the device was doing to the app
# while we measured it.
#
# The reason they are here is `compare`. The same code on a lower clock takes
# longer, and a comparison that cannot see the clock reports that as a
# regression — a table of grown rows for an app nobody changed. Without these
# events the report has no way to tell one from the other, and neither has
# anybody reading it.
#
# `power/cpu_frequency` fires when the governor changes a frequency, so its
# volume follows the governor rather than the workload. Measured on an
# SM-A515F (Android 13, 8 cores, two cpufreq policies) over three 12-second
# cold starts: 4564–4940 samples per trace, about 400 a second, 1.6% of all
# ftrace events in the same trace, and the buffer never overran. `power/
# cpu_idle` is the expensive one — it fires on every idle-state transition on
# every core — and it is deliberately NOT here: we read the clock only over
# intervals where our own threads were on a CPU, and a CPU running our thread
# is by definition not idle.
#
# `sched/sched_blocked_reason` fires when a task blocks, not while it runs, so
# it is cheap. It carries two things and only one of them survives a
# production device. `io_wait` reaches `thread_state.io_wait` and works: on
# the A51 it was filled in for 6486 of 6683 uninterruptible-sleep intervals.
# `caller` is a kernel address that perfetto turns into
# `thread_state.blocked_function` by reading /proc/kallsyms — which is
# unreadable on a production build, so `blocked_function` came back NULL for
# every row, with and without `symbolize_ksyms`. Anything built on the name of
# the blocking function is for a userdebug kernel; `io_wait` is what the rest
# of us get, and it is enough to tell disk waiting from other blocking.
#
# The thermal pair is polled by the kernel and costs nothing worth measuring.
# It is also the one that earned its place fastest: on the same three runs the
# A51 reached 76 °C and the kernel throttled `thermal-cpufreq-1` during two of
# them, so the numbers in that report are the app on a slowed machine — which
# is precisely the sentence the report could not say before.
#
# An event the kernel does not have is not an error: perfetto records the rest
# and lists it under unknown, the same tolerance frametimeline relies on above.
ENVIRONMENT_EVENTS = [
    "power/cpu_frequency",
    "sched/sched_blocked_reason",
    "thermal/thermal_temperature",
    "thermal/cdev_update",
]

# Memory pressure, once a second. No counter list on purpose: naming counters
# means naming enum constants, and a misspelled one is a config that does not
# parse on the device. Without the list perfetto records the whole of
# /proc/meminfo and /proc/vmstat, which at 1 Hz is a rounding error.
#
# Single braces, unlike the template above: this block is substituted into the
# result of `str.format`, so it never passes through one.
SYS_STATS_SOURCE = """
data_sources: {
  config {
    name: "linux.sys_stats"
    sys_stats_config {
      meminfo_period_ms: 1000
      vmstat_period_ms: 1000
    }
  }
}"""

# Callstack sampling, `runner.sampling`: what a thread was running when no
# slice says, named in the round that finds it rather than one round of
# `trace {}` blocks later. Off unless asked for, because it costs the app time.
#
# The first two choices were settled by recording on a device (SM-A515F,
# Android 13, a `user` build, the platform's own traced_perf):
#
# - No process filter. traced_perf judges a new process once, by its
#   /proc/pid/cmdline at its first sample, and one that does not match is
#   dropped for the rest of the session. A process just forked from zygote
#   still carries zygote's name, so `scope { target_cmdline }` lost the cold
#   start in four recordings of seven and caught nothing of it at all. Without
#   the filter it was caught three times of three. Every process is sampled
#   then, and only a profileable or debuggable one gets a stack, so the trace
#   holds the app's stacks and little else.
# - User frames only. Kotlin and Java frames came through by name, whether
#   interpreted, JIT-compiled or compiled ahead of time; the kernel's frames
#   name nothing a project can change.
#
# The third is a buffer of its own: samples that fill it stop there, and never
# push out the sched and atrace events every detector reads.
#
# Doubled braces, like the template: this one goes through str.format for
# the rate before it is substituted.
PERF_BUFFER = "buffers: {{ size_kb: {buffer_kb} fill_policy: DISCARD }}\n"
PERF_SOURCE = """
data_sources: {{
  config {{
    name: "linux.perf"
    target_buffer: 1
    perf_event_config {{
      timebase {{ frequency: {hz} }}
      callstack_sampling {{ kernel_frames: false }}
    }}
  }}
}}"""

# `sampling: true` means this rate. On the A51 a cold start of 1.36 s,
# recorded the way `collect` records it, took 186 ms longer at this rate than
# without a sampler (95% sure: 68 to 263). At 250 Hz, filtered to the app, it
# had cost much the same, 156 ms: the sampler costs by being there more than
# by its rate. What the rate decides is whether the unwinding keeps up. At
# 100 Hz every one of the app's samples in the window came with a stack,
# wherever the recording got stacks at all; at 250 Hz 77 to 85% did, and at
# 1 kHz one in seven came without, every one of them in the busiest seconds.
# Perfetto advises staying under 200 Hz for Java and Kotlin stacks, which are
# expensive to unwind.
SAMPLING_HZ = 100
SAMPLING_ADVISED_MAX_HZ = 200

DEVICE_TRACE = "/data/misc/perfetto-traces/echolot.pftrace"

# Config keys that describe a recording we make ourselves. In gradle mode the
# macrobenchmark has already made it, so every one of these is inert — and
# they are the keys most likely to be copied in from a launch-mode config and
# believed.
# The keys of `runner:` read here, with the two `collect` in main.py reads
# before it calls here, `iterations` and `device`. stabilize.py,
# composenames.py and power.py declare the rest; Config.load refuses any
# other key by name, so `iteratons: 3` is not five repeats without a word
# (#737, #828).
MODE = key("runner", "mode", TEXT, "launch",
           "How a repeat is recorded: launch, command or gradle.")
ITERATIONS = key("runner", "iterations", INTEGER, 5,
                 "How many repeats `collect` records; `-n` wins over it.")
DEVICE = key("runner", "device", TEXT, None,
             "The serial of the device to record on; `--device` wins over it.")
ACTIVITY = key("runner", "activity", TEXT, None,
               "The activity launch mode starts, `pkg/Class` or a class's full name; "
               "the launcher's when left out.")
COMMAND = key("runner", "command", TEXT, None,
              "What command mode runs on the host for each repeat.")
DURATION_MS = key("runner", "duration_ms", NUMBER, 12000,
                  "How long each repeat records, in milliseconds.")
RESET_POLICY = key("runner", "reset_policy", TEXT, "force-stop",
                   "What happens between repeats: force-stop or none.")
WARMUP = key("runner", "warmup", INTEGER, 0,
             "How many times the app is launched before the round without being "
             "recorded; 0, none, by default.")
SAMPLING = key("runner", "sampling", SHAPES, None,
               "Stack sampling: true, false, or a rate in Hz.")
ATRACE_CATEGORIES = key("runner", "atrace_categories", TEXTS, None,
                        "The atrace categories recorded, over the default ones.")
BUFFER_KB = key("runner", "buffer_kb", INTEGER, 131072,
                "Perfetto's buffer, in kilobytes.")
ENVIRONMENT = key("runner", "environment", FLAG, True,
                  "Whether thermal, frequency and battery counters are recorded.")
GRADLE_TASK = key("runner", "gradle_task", TEXT, None,
                  "The macrobenchmark task gradle mode runs.")
GRADLE = key("runner", "gradle", TEXT, "./gradlew",
             "The gradle wrapper gradle mode runs.")
GRADLE_ARGS = key("runner", "gradle_args", TEXTS, None,
                  "The arguments after the task, each passed as one.")
PROJECT_ROOT = key("runner", "project_root", TEXT, ".",
                   "Where gradle mode runs, from the config's directory.")
TIMEOUT_S = key("runner", "timeout_s", NUMBER, 3600,
                "How long gradle mode waits for its task, in seconds.")

RECORDING_KNOBS = (ENVIRONMENT.name, ATRACE_CATEGORIES.name, BUFFER_KB.name,
                   DURATION_MS.name, RESET_POLICY.name, SAMPLING.name, "compose_names",
                   "recomposition_tracing", WARMUP.name)

# What `runner.compose_names` adds to the recording: the Perfetto SDK's events
# in the category Compose writes to, and nothing any other SDK on the device
# sends (see composenames.py).
TRACK_EVENT_SOURCE = """
data_sources: {
  config {
    name: "track_event"
    track_event_config {
      disabled_categories: "*"
      enabled_categories: "rendering"
    }
  }
}
"""

# `perfetto --background-wait` returns once every data source has started,
# and a `track_event` source waits on every process on the device that has
# the Perfetto SDK. Frozen background apps never answer: on an SM-A515F it
# came back after 22 s, past the end of a 12 s recording, and the launch
# was missed whole. So a recording with composable names detaches at once,
# and the scenario starts this long after — every one of seven cold starts
# on that device was in its recording.
TRACK_EVENT_START_S = 2

# `--background-wait` came in Android 12. The `perfetto` of an Android 11
# phone knows only `--background`, and refuses the other before it records
# anything: `perfetto: unrecognized option `--background-wait'` (#1403). A
# round there starts each recording detached, as a round with composable
# names does, and the scenario `TRACK_EVENT_START_S` after it. On a Redmi
# 10C with Android 11, the first event of three such recordings was 90 to
# 110 ms after `perfetto` started: two seconds is far more than its data
# sources take there, and a launch is in the recording whole.
_NO_BACKGROUND_WAIT = re.compile(r"(unrecognized|unknown|invalid) option\W+background-wait")


class RunnerError(Exception):
    """A device or scenario problem, said as a sentence rather than a traceback.

    `gist` is the one line of it worth keeping where there is room for no
    more: the `collect` line of `echolot`, and the head of the run log's
    `error`. It is the first line unless whoever raised it knows better, and
    for a scenario command that failed it does. That message opens with "the
    scenario command returned 1:" every time, the progress file used to keep
    exactly that line, and so after any gradle failure at all the `collect`
    line of `echolot` named no cause. See `failure_gist`.
    """

    # What a scenario command that failed printed, stdout and stderr; None
    # for every other failure.
    printed: tuple[str, str] | None = None
    # Where a gradle round that failed kept the traces it wrote
    # (`keep_failed`); None where it kept none.
    kept: Path | None = None
    # What the traces of each test that failed in such a round say of the
    # scenario's end (`gradle_failed`), as {"test", "said"}; None for none.
    reached: list[dict[str, str]] | None = None
    # Why no device can be recorded on, as data a page says in its own
    # language (`ready.device_said`), where `pick_device` raised it: ("missing",
    # the serial named, the serials connected), ("none",), or ("states",
    # [(serial, state, detail), ...]). None for every other failure.
    why: tuple[Any, ...] | None = None

    def __init__(self, message: str = "", gist: str | None = None):
        super().__init__(message)
        first = next((ln.strip() for ln in message.splitlines() if ln.strip()), "")
        self.gist = gist or first


class AdbNotFound(RunnerError):
    """adb itself is missing: a fact about this machine, not about a device.

    A class of its own because `scan` answers it differently from every other
    failure. No adb is worth one quiet note; an adb that is there and timed
    out, or refused, is a problem worth its own words — and both used to read
    "adb is not on PATH".
    """


class SeveralDevices(RunnerError):
    """Several devices are ready and none was named: `pick_device` cannot pick.

    A class of its own because what to do differs by where it is read. The
    message is `collect`'s, which has `--device`; the start page has no such
    flag, and says what to do there in its own words, from `serials` (#1282).
    """

    def __init__(self, serials: list[str]):
        super().__init__(
            f"several devices connected: {', '.join(serials)}. "
            f"Pick one with --device <serial>, or runner.device in local.yml.")
        self.serials = list(serials)


# --- what a failed scenario command said, and what to do about it -------------
#
# Gradle writes the useful half of a failure to stdout — the instrumentation's
# own exception, the benchmark's refusal — and the boilerplate half to stderr
# ("FAILURE: Build failed with an exception"). `run_command` used to print
# stderr when there was any, which on every macrobenchmark failure was the
# half that says nothing. The lines that matter are picked out of both.
_INTERESTING = re.compile(
    r"FAILED|failing tests|What went wrong|Exception|Error|ERRORS|checksum|suppress|"
    r"not found|No online|offline|denied|INSTALL_FAILED", re.IGNORECASE)
# Gradle's line for a task it ran: `> Task :buildSrc:checkKotlinGradlePlugin
# ConfigurationErrors SKIPPED`, `> Task :app:reportReleaseComposeMappingErrors`.
# A task's name is no cause, whatever words are in it; only a task that FAILED
# says where the failure was.
_TASK = re.compile(r"^\s*> Task\s")
# The connected test task's own sentence for tests that failed, after
# "What went wrong": `> There were failing tests. See the report at: …`.
_FAILING = re.compile(r"failing tests", re.IGNORECASE)
_BOILERPLATE = re.compile(
    r"^\s*(\*|>)?\s*(Try:|Run with --|Get more help|BUILD FAILED|"
    r"Deprecated Gradle|You can use|See https://docs\.gradle)")
# A warning the build printed on its way, long before anything failed: D8's
# `WARNING: …/isoparser-1.9.41.jar: D8: … error: Could not assign …`, Kotlin's
# `w: …`. Words like "error" are in them, and the first such line was taken
# for the cause of a test that failed minutes later (#521).
_WARNING = re.compile(r"^\s*(WARNING\b|w:\s)")

# Failures a macrobenchmark run produces by the shape of the device or the
# build rather than by anything in the scenario, each with the one thing that
# fixes it. Every entry came off a real run, and each cost an agent a
# round of reading gradle output to arrive at the same sentence.
def _suppress(text: str) -> str:
    """The suppressErrors hint, with the names the benchmark refused.

    A fixed list suppressed nothing that failed for `DEBUGGABLE`, and the
    next run failed the same way after a full gradle build.
    """
    m = re.search(r"ERRORS \(not suppressed\):\s*([A-Z][A-Z0-9_,\- ]*)", text or "")
    names = ",".join(n.strip() for n in m.group(1).split(",") if n.strip()) if m else ""
    return ("the benchmark refuses this device or its state (EMULATOR, LOW-BATTERY, "
            "UNLOCKED, DEBUGGABLE …). Fix the state it names, or add "
            "-Pandroid.testInstrumentationRunnerArguments.androidx.benchmark."
            f"suppressErrors={names or '<the names it lists>'} to runner.gradle_args")


# The Gradle properties that sign every APK of a build with a key named on the
# command line, in place of the signingConfig its build type names: the
# keystore, its password, the key's alias and the key's password.
SIGNING = ("android.injected.signing.store.file", "android.injected.signing.store.password",
           "android.injected.signing.key.alias", "android.injected.signing.key.password")


def debug_keystore() -> Path:
    """Where the Android tools keep this computer's debug key, the one every
    debug build is signed with: in `ANDROID_USER_HOME` where that is set, in
    `.android` under `ANDROID_SDK_HOME` where that is, else in `~/.android`."""
    user = os.environ.get("ANDROID_USER_HOME")
    if user:
        return Path(user) / "debug.keystore"
    sdk_home = os.environ.get("ANDROID_SDK_HOME")
    return (Path(sdk_home) if sdk_home else Path.home()) / ".android" / "debug.keystore"


def signing_args() -> list[str]:
    """The four `-P` arguments that sign a gradle round's APKs with this
    computer's debug key. Its passwords and alias are the same on every
    computer: the Android tools make the key that way."""
    store, password, alias, key_password = SIGNING
    return [f"-P{store}={debug_keystore()}", f"-P{password}=android",
            f"-P{alias}=androiddebugkey", f"-P{key_password}=android"]


def signs(section: dict) -> bool:
    """Whether a runner section's gradle_args name a key to sign with."""
    return any(f"{SIGNING[0]}=" in arg for arg in _listed(section, GRADLE_ARGS))


def sign_words() -> str:
    """How a gradle round's APKs get signed with this computer's debug key,
    as the sentence a person or an agent acts on. A scenario's own
    gradle_args take the place of the shared list, so the arguments go into
    the list the round reads."""
    made = "" if debug_keystore().exists() else ", which the first debug build made on it creates,"
    return (f"With this computer's debug key{made} add these four to `runner.gradle_args`, in the scenario's "
            "own list where it has one (it replaces the shared one): "
            + ", ".join(f"`{arg}`" for arg in signing_args()) + ".")


def _unsigned(_text: str) -> str:
    """The hint for an APK the phone refused because nothing signed it."""
    return (f"the APK is not signed, and a phone installs only signed ones. Sign it. {sign_words()} "
            "Or give gradle the keys the build script signs with")


# Each hint is a sentence, or a function of the failure's text for one that
# has to quote it.
KNOWN_FAILURES: list[tuple[re.Pattern, str | Callable[[str], str]]] = [
    (re.compile(r"perfetto ?sdk|libtracing_perfetto|binary (verification|version|missing)",
                re.IGNORECASE),
     "the Perfetto SDK half of the benchmark's tracing could not be set up in the "
     "app — usually a stale libtracing_perfetto.so in its code_cache. Reinstall "
     "the app or `adb shell pm clear <package>` where the device allows it; or "
     "turn that half off and keep the atrace half, which still carries the "
     "app's own sections: add "
     "-Pandroid.testInstrumentationRunnerArguments.androidx.benchmark."
     "perfettoSdkTracing.enable=false to runner.gradle_args"),
    (re.compile(r"ERRORS \(not suppressed\)|suppressErrors", re.IGNORECASE),
     _suppress),
    # The phrases that say there is no device. A bare `DeviceException` is
    # not one: AGP wraps a failed install in it, and that failure was sent
    # to `adb devices` before it was told to uninstall the app.
    (re.compile(r"No online devices|no devices/emulators found|device offline|"
                r"No connected devices", re.IGNORECASE),
     "gradle found no device it could use: `adb devices` should list one as "
     "`device`, and a serial named with --device or runner.device — which "
     "reaches gradle as ANDROID_SERIAL — has to be one of those listed"),
    # The macrobenchmark stops a cold start that finds the app's process
    # there. Nothing in the config causes it, and a round after it most
    # often records every launch.
    (re.compile(r"must not be running prior to cold start", re.IGNORECASE),
     "the app was still running when the benchmark wanted a cold start: "
     "something started it again, or the launch before had not ended. Often "
     "a one-off: record again, and if it repeats, look for a service or a "
     "broadcast that starts the app"),
    # A release build whose signingConfig is null where its keys are not:
    # the phone refuses the APK with this code, and the connected test task
    # may still end well (#1169). Uninstalling, the hint below, does nothing
    # for it.
    (re.compile(r"INSTALL_PARSE_FAILED_NO_CERTIFICATES"), _unsigned),
    (re.compile(r"INSTALL_FAILED|Installation failed|signatures do not match",
                re.IGNORECASE),
     "the APK did not install: uninstall the app on the device first — a build "
     "signed differently cannot go over the one that is there"),
]


# How a connected test task says an APK did not go onto the phone. The
# plugin's own line names the APK (`Failed to install APK <path>: …`), and the
# phone's reason is a code, on that line or one of the next few: adb's
# `adb: failed to install <path>: Failure [INSTALL_PARSE_FAILED_NO_CERTIFICATES:
# …]`, ddmlib's `InstallException: INSTALL_FAILED_UPDATE_INCOMPATIBLE: …`.
# "Failed to uninstall" is another line: the task clearing the phone first.
_NOT_INSTALLED = re.compile(r"\bfailed to install\b|\bInstallException\b|\bINSTALL_(?:PARSE_)?FAILED_",
                            re.IGNORECASE)
_INSTALL_CODE = re.compile(r"\bINSTALL_(?:PARSE_)?FAILED_[A-Z0-9_]+")
_REFUSED = re.compile(r"Failure \[(?P<why>[^\]]+)\]")
_APK_NAME = re.compile(r"([^\s/\\:'\"]+\.apk)\b")


@dataclass(frozen=True)
class NotInstalled:
    """An APK a gradle round could not put on the phone: the file's name,
    where a line names it, and the phone's reason, its code first."""

    apk: str | None
    reason: str


def not_installed(out: str, err: str) -> NotInstalled | None:
    """The first APK the output says did not install, or None. The reason is
    the phone's: what adb's `Failure [...]` holds, else the line from its
    code on, else the line that says the install failed."""
    lines = [ln.strip() for ln in f"{out or ''}\n{err or ''}".splitlines() if ln.strip()]
    for i, line in enumerate(lines):
        if not _NOT_INSTALLED.search(line):
            continue
        near = lines[i:i + 4]
        apk = next((m.group(1) for m in map(_APK_NAME.search, near) if m), None)
        coded = next((ln for ln in near if _INSTALL_CODE.search(ln)), None)
        if coded is None:
            reason = line
        else:
            refused = _REFUSED.search(coded)
            reason = refused.group("why") if refused else coded[_INSTALL_CODE.search(coded).start():]
        return NotInstalled(apk, reason.strip()[:300])
    return None


# Gradle's own account of why a build failed: the lines under "* What went
# wrong:", each cause indented under the one it explains, down to "* Try:".
# They are in the build's own words — "A problem occurred configuring root
# project", "Dependency requires at least JVM runtime version 21" — which
# `_INTERESTING` does not know, and only the heading was kept (#1168). Under
# "* Try:" is Gradle's advice: a line `_BOILERPLATE` does not know ("Run this
# build using a Java 21 or newer JVM") is about this failure, the rest about
# every one.
_WENT_WRONG = re.compile(r"^\s*\*\s*What went wrong:")
_TRY = re.compile(r"^\s*\*\s*Try:")
# Where either ends: Gradle's next section (`* Exception is:`), the end of the
# build, or what stands between two failures of one build.
_SECTION_END = re.compile(r"^\s*(\*\s|BUILD (FAILED|SUCCESSFUL)|FAILURE:|={10,}|\d+: Task failed)")
REASON, ADVICE = "reason", "advice"


def _sections(stream: str):
    """Each line of a stream with the part of Gradle's report it is in:
    `REASON` under "* What went wrong:", `ADVICE` under "* Try:", None for
    any other line and for the two headings."""
    within = None
    for line in stream.splitlines():
        if _WENT_WRONG.match(line) or _TRY.match(line):
            within = REASON if _WENT_WRONG.match(line) else ADVICE
            yield None, line
            continue
        if within and _SECTION_END.match(line):
            within = None
        yield within, line


def failure_lines(out: str, err: str, limit: int = 20) -> list[str]:
    """The lines of a failed command worth reading, out of both streams.

    Both, in order, deduplicated: the instrumentation error on stdout and
    the "What went wrong" block on stderr are two halves of one story. That
    block is kept whole, with the indentation that says which cause is under
    which, and so is Gradle's advice for this failure. Elsewhere, the lines
    that look like a failure. When nothing matches, the tail of whatever was
    printed — a failure that says nothing recognisable is still a failure.
    """
    picked: list[str] = []
    seen: set[str] = set()
    for stream in (out or "", err or ""):
        for part, line in _sections(stream):
            text = line.strip()
            if not text or text in seen:
                continue
            if part == REASON:
                seen.add(text)
                picked.append(line.rstrip()[:300])
                continue
            if _BOILERPLATE.match(line) or _WARNING.match(line):
                continue
            if part == ADVICE or (_INTERESTING.search(text) and not (
                    _TASK.match(line) and not _TEST_FAILED.search(text))):
                seen.add(text)
                picked.append(text[:300])
    if not picked:
        # The first stream with anything in it: a stderr of one newline is
        # truthy, and the cause on stdout was reported as nothing printed.
        tail = ((err or "").strip() or (out or "").strip()).splitlines()
        picked = [ln.strip()[:300] for ln in tail[-limit:] if ln.strip()]
    return picked[-limit:]


def hints(text: str) -> list[str]:
    """What to do, for every known failure the text names."""
    return [hint(text) if callable(hint) else hint
            for pattern, hint in KNOWN_FAILURES if pattern.search(text or "")]


def _fixes(lines: list[str], out: str, err: str) -> list[str]:
    return hints("\n".join(lines) + "\n" + (out or "")[-4000:] + (err or "")[-4000:])


def failure_message(command: str, code: int, out: str, err: str) -> str:
    lines = failure_lines(out, err)
    msg = f"the scenario command returned {code}:\n  {command[:300]}\n"
    msg += "\n".join(f"  {ln}" for ln in lines)
    for hint in _fixes(lines, out, err):
        msg += f"\n→ {hint}"
    return msg


# An exception with its message, or an error line of adb's own:
# `java.lang.IllegalStateException: Issue while enabling …`, `adb: error: …`.
# Gradle's frame around it — "Execution failed for task", "What went wrong"
# — says where the failure happened, which the command line already said.
_THROWN = re.compile(r"(Exception|Error)\b\s*:\s*\S", re.IGNORECASE)
# A JVM class that was thrown, by its name: `SetupHelper$SetupException: …`,
# `AssertionError: …`. A lowercase `error:` is a word in a sentence as often.
_CLASS_THROWN = re.compile(r"[A-Za-z0-9_$.]*[a-z0-9_$](Exception|Error)\s*:\s*\S")
# Gradle's line for a test that failed; what the test threw comes after it.
_TEST_FAILED = re.compile(r"\bFAILED\s*$")


def _cause(out: str, err: str) -> str | None:
    """The innermost cause Gradle gave under "* What went wrong:": the last
    line it marks with `>`, without the mark. None where there is none: the
    block's first line is Gradle's frame, "Execution failed for task …",
    which says where the failure was and not why."""
    for stream in (err or "", out or ""):
        marked = [line.strip() for part, line in _sections(stream)
                  if part == REASON and line.strip().startswith(">")]
        if marked:
            return marked[-1].lstrip("> ").strip()
    return None


def _advice(out: str, err: str) -> list[str]:
    """Gradle's advice under "* Try:" for this failure, without its marks."""
    said = [line.strip().lstrip("> ").strip() for stream in (out or "", err or "")
            for part, line in _sections(stream)
            if part == ADVICE and line.strip() and not _BOILERPLATE.match(line)]
    return list(dict.fromkeys(said))


def failure_gist(code: int, out: str, err: str) -> str:
    """The one line of a failed command that says why, and what fixes it.

    Of the lines `failure_lines` picked: one a known failure matches, else
    what was thrown — a JVM exception by its class name, the first after a
    test's `FAILED` line before any other — else a lowercase `error:` line,
    else gradle's "there were failing tests", else the innermost cause under
    Gradle's "What went wrong", else the first that looked interesting, else
    the last thing the command printed. Then every hint, whole — the hint is
    the half an agent acts on, and the run log cuts what it keeps at 800
    characters, so it goes near the front rather than after twenty lines of
    gradle — and Gradle's own advice for the failure after them.
    """
    lines = failure_lines(out, err)
    failed = next((i for i, ln in enumerate(lines) if _TEST_FAILED.search(ln)), None)
    after = lines[failed + 1:] if failed is not None else []
    cause = _cause(out, err)
    said = ([ln for ln in lines if hints(ln)]
            or [ln for ln in after if _CLASS_THROWN.search(ln)]
            or [ln for ln in lines if _CLASS_THROWN.search(ln)]
            or [ln for ln in lines if _THROWN.search(ln)]
            or [ln for ln in lines if _FAILING.search(ln)]
            or ([cause] if cause else [])
            or [ln for ln in lines if _INTERESTING.search(ln)]
            or lines[-1:]
            or [f"the scenario command returned {code} and printed nothing"])[0]
    return " → ".join([said.strip()[:200], *_fixes(lines, out, err), *_advice(out, err)])


# --- where a collect stands, for whoever asks while it runs -------------------
#
# A macrobenchmark round is minutes of silence: fifteen iterations of a
# cold start, a gradle build in front of them. The agent that started it
# waits on a background task and asks `echolot` what is going on, and the
# answer used to be the trace count from the last run. This file is the
# answer: written when the run starts, once per iteration, and when it ends,
# with why, when it ended badly. `status` reads it.
PROGRESS_FILE = Path(".echolot") / "log" / "collect.json"
# Everything the last gradle round printed, its build and its tests, whole: a
# failure's own lines are what the error quotes, and the rest of a reason is
# here. `collect` names it under the error, and the page beside its own log.
GRADLE_LOG = Path(".echolot") / "log" / "gradle.log"
# Where a gradle round stands, in the progress file's `phase`: its build, and
# from the first line of the connected test task on, the phone, where
# `written` counts the traces the macrobenchmark has written there so far, one
# a launch (`GradleWatch`). Without them a round was one line on the start
# page for anything from fifty seconds to eight and a half minutes, and a
# build that hangs read the same as twenty launches going well. `written` is
# not `done`: a round stopped halfway leaves those traces on the phone, and
# none of them is kept.
BUILDING, ON_PHONE = "build", "phone"
# Where the connected test task has the macrobenchmark write its traces on the
# phone, for the plugin to pull when the tests have ended: the
# instrumentation's additional test output, in a package's own media folder.
# The plugin pulls them only then, so the build's folder has none until the
# end. The phone's is listed at most every `PHONE_EVERY_S`, less than once a
# launch (sixteen seconds each in the field): a shell and an `ls`, beside the
# shell commands the macrobenchmark runs itself around every launch.
PHONE_TRACES = "/sdcard/Android/media/*/additional_test_output"
PHONE_EVERY_S = 10.0
# How often a command that is watched while it runs is asked how far it is.
TICK_S = 1.0


def round_words(progress: dict, expect: int | None = None) -> str | None:
    """Where a gradle round is, from its progress file, in words: its build,
    or the phone, with the launches recorded there so far. While fewer than
    `expect` are, the launch under way is named: a launch is counted when its
    trace is written, not when it begins. None for a file that says neither,
    as an older collect's does."""
    phase = progress.get("phase")
    if phase == BUILDING:
        return "building the app"
    if phase == COLLECTING:
        return "collecting the traces"
    if phase != ON_PHONE:
        return None
    written = progress.get("written")
    written = written if isinstance(written, int) and not isinstance(written, bool) and written > 0 else 0
    if not written:
        return "on the phone, getting the app ready"
    if expect and written < expect:
        return f"on the phone, launch {written + 1} of {expect}"
    return f"on the phone, {written} {'launch' if written == 1 else 'launches'} recorded"


def traces_on_phone(phone: str, run: Callable[..., str] | None = None) -> set[str] | None:
    """The traces in the macrobenchmark's folders on the phone, by path: a
    read, and nothing more. None where adb did not answer. A folder that is
    not there lists nothing, and `true` keeps that from reading as adb
    failing. By path, and not by name: a round stopped halfway leaves them
    there, and what it left is removed by path (#1392)."""
    try:
        out = (run or _run)(["adb", "-s", phone, "shell", f"ls -d {PHONE_TRACES}/* 2>/dev/null; true"], timeout=15)
    except RunnerError:
        return None
    return {name for name in (line.strip() for line in out.splitlines())
            if name.endswith((".perfetto-trace", ".pftrace"))}


# The lines that say a gradle round's task is on the device: the header of
# the connected test task in Gradle's plain output, `> Task
# :benchmark:connectedBenchmarkAndroidTest`, or of the task the config names,
# and the test engine's first line there, "Starting 1 tests on Pixel 6 - 14"
# from older plugins and "Running tests on devices: SM-A515F - 13" from newer.
_TASK_HEAD = re.compile(r"^> Task (\S+)")
_CONNECTED = re.compile(r"connected\w*AndroidTest")
_TESTS_BEGIN = re.compile(r"^(?:Running tests on devices: |Starting \d+ tests? on )")


class GradleWatch:
    """A gradle round's task while it runs, told to `tell`, the progress
    file: `phase` turns from the build to the phone at the first line that
    says the task is on the device, and from then on `written` counts the
    traces the macrobenchmark wrote on `phone` after the first look there.
    That look comes within a second of the line, before the app is even
    installed, so it holds what an earlier round left and none of this one.

    `heard` is handed each line the task prints, by the thread that reads
    them. `tick` is called about once a second by the one that waits for the
    task, and it alone writes the file and asks the phone. A phone that is
    not known, or that does not answer, leaves `written` where it was.
    """

    def __init__(self, task: str, phone: str | None, tell: Callable[..., None], *,
                 look: Callable[[str], set[str] | None] | None = None,
                 clock: Callable[[], float] | None = None, every: float | None = None,
                 wrote: Wrote | None = None):
        import time
        self.wrote = wrote
        self.own = str(task).rsplit(":", 1)[-1]
        self.phone, self.tell = phone, tell
        self.look = look or traces_on_phone
        self.every = PHONE_EVERY_S if every is None else every
        self.clock = clock or time.monotonic
        self.on_phone = False
        self.told = False
        self.looked: float | None = None
        self.before: set[str] | None = None
        self.written = 0

    def heard(self, line: str) -> None:
        if self.on_phone:
            return
        head = _TASK_HEAD.match(line)
        name = head.group(1).rsplit(":", 1)[-1] if head else None
        if (name is not None and (name == self.own or _CONNECTED.fullmatch(name))) or _TESTS_BEGIN.match(line):
            self.on_phone = True

    def tick(self) -> None:
        if not self.on_phone:
            return
        if not self.told:
            self.told = True
            self.tell(phase=ON_PHONE)
        now = self.clock()
        if not self.phone or (self.looked is not None and now - self.looked < self.every):
            return
        self.looked = now
        names = self.look(self.phone)
        if names is None:
            return
        if self.before is None:
            self.before = names
        new = names - self.before
        written = len(new)
        # Each new one, by its path, for what a round stopped here leaves
        # on the phone (#1392).
        if self.wrote is not None and self.phone:
            for path in sorted(new):
                if path.startswith("/"):
                    self.wrote.phone(self.phone, path)
        if written != self.written:
            self.written = written
            self.tell(written=written)


# The stages of one repeat in launch and command modes, in the order
# `record_one` and the loop of `collect` go through them, as the progress file
# names them (`stage`): the app stopped, the phone cooled, the trace started
# (the screen looked at, the app stopped again if it came back, perfetto
# begun), the app launched or the scenario's command run, the rest of the
# trace's own window waited out, and the trace pulled and named. A round
# lists the ones it goes through in `stages`: no stop without
# `reset_policy: force-stop`, no cooling without `runner.cooldown`.
STOP, COOL, TRACE, OPEN, RUN, RECORD, SAVE = "stop", "cool", "trace", "open", "run", "record", "save"
# A round's last phase, after its task: the traces copied off the build.
COLLECTING = "collect"
# A macrobenchmark round's, in `stages` too: its stage is `phase` (the phone's
# split in two by `written`: getting the app ready, then its launches), and a
# wait for the phone to cool before the task is the cooling fields.
LAUNCHES = "launches"
ROUND_STAGES = (COOL, BUILDING, ON_PHONE, LAUNCHES, COLLECTING)


class Stages:
    """Where a repeat is, told to `tell` as the progress file's `stage` and
    `stage_at` (epoch seconds) each time it moves on, with `traced_at` and
    `trace_s`, when perfetto began and how long its own window runs, and
    `spent`, what the stages it went through so far took. What the
    stages of each kept repeat took goes into `took`, one object a repeat:
    the seconds of each stage it went through, and of a wait for the phone
    to cool, the reading it ended at, the target and how it ended
    (`cooled`: the target was reached, the reading stopped falling, or the
    limit came). A repeat set aside and recorded again starts its stages
    over. Nothing is written between stages: the page asks for the time."""

    def __init__(self, tell: Callable[..., None], clock: Callable[[], float] | None = None):
        import time
        self.tell, self.clock = tell, clock or time.time
        self.at: float | None = None
        self.name: str | None = None
        self.spent: dict[str, float] = {}
        self.took: list[dict] = []

    def enter(self, name: str, **also) -> None:
        now = self.clock()
        self._close(now)
        self.name, self.at = name, now
        self.tell(stage=name, stage_at=now, spent=dict(self.spent), **also)

    def _close(self, now: float) -> None:
        if self.name is not None and self.at is not None:
            self.spent[self.name] = round(self.spent.get(self.name, 0.0) + max(0.0, now - self.at), 1)

    def again(self) -> None:
        """The repeat is recorded again: what it took so far is not kept."""
        self.spent, self.name, self.at = {}, None, None

    def kept(self, cooled: dict | None = None) -> None:
        self._close(self.clock())
        entry: dict = {"s": dict(self.spent)}
        if cooled:
            entry["cooled"] = cooled
        self.took.append(entry)
        self.spent, self.name, self.at = {}, None, None
        self.tell(took=list(self.took), stage=None, stage_at=None, traced_at=None, spent={})


def cooled_as(waited: float, cooldown: dict | None, limit: int | None) -> dict | None:
    """How a repeat's wait for the phone to cool ended, for `took`: how long,
    at what reading, against which target, and why it ended. None where it
    did not wait."""
    if not waited or not cooldown or cooldown.get("before_c") is None or cooldown.get("max_c") is None:
        return None
    c, target = cooldown["before_c"], cooldown["max_c"]
    end = "target" if c <= target else "limit" if limit is not None and waited >= limit else "level"
    return {"s": round(waited, 1), "c": c, "target_c": target, "end": end}


class Progress:
    """The collect in flight, as a file `status` can read."""

    def __init__(self, path: Path):
        self.path = path
        # Shared with the reader (`files.read_collect`).
        self.state: dict = {"schema": files.COLLECT_SCHEMA}

    def update(self, **fields) -> None:
        self.state.update(fields)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            # Progress is a courtesy; a collect that cannot write it still
            # collects.
            pass


class Wrote:
    """What a round writes, told to the progress file as it writes it
    (#1392): `wrote`, the paths in the project, a trace before it is pulled
    or copied; `phone`, each path on a phone, with its serial, before
    anything is written there; `built`, the macrobenchmark's own traces a
    failed round copied, with their size and time, which tell them from the
    next run's of the same names. A round that ends badly is filed with
    this record (`leftovers.ended`), and what it left is found from it
    alone, never by a pattern over a folder."""

    def __init__(self, tell: Callable[..., None]):
        self.tell = tell
        self.files: list[str] = []
        self.phones: list[dict[str, str]] = []
        self.builds: list[dict[str, Any]] = []

    def file(self, path: Path) -> None:
        said = str(Path(path).absolute())
        if said not in self.files:
            self.files.append(said)
            self.tell(wrote=list(self.files))

    def phone(self, serial: str, path: str) -> None:
        entry = {"serial": str(serial), "path": str(path)}
        if entry not in self.phones:
            self.phones.append(entry)
            self.tell(phone=list(self.phones))

    def built(self, path: Path) -> None:
        try:
            st = path.stat()
        except OSError:
            return
        self.builds.append({"path": str(Path(path).absolute()), "size": st.st_size, "mtime": st.st_mtime})
        self.tell(built=list(self.builds))


def _run(args: list[str], stdin: str | None = None, timeout: int = 120) -> str:
    try:
        done = subprocess.run(args, input=stdin, capture_output=True,
                              text=True, timeout=timeout)
    except FileNotFoundError:
        raise AdbNotFound(
            "adb not found. It ships in the Android SDK platform-tools; "
            "make sure that directory is on PATH."
        ) from None
    except subprocess.TimeoutExpired:
        raise RunnerError(
            f"no answer within {timeout}s from: {' '.join(args)}") from None
    if done.returncode != 0:
        said = (done.stderr or done.stdout).strip()
        # The last line is the one that says why: adb's `error: …`, or
        # perfetto's own complaint under the lines it logs on the way.
        last = said.splitlines()[-1].strip() if said else f"exit {done.returncode}"
        if Path(args[0]).name == "adb" and sandbox.adb_refused(said):
            # An agent's sandbox refused adb's server its port on localhost.
            # What adb prints then is twenty lines of its startup log, and
            # `collect` passed them on whole: no word in them says sandbox
            # (#190). The sentence that does, and adb's own last line.
            told = sandbox.adb_message(last[:200])
            raise RunnerError(told, gist=told.splitlines()[0])
        raise RunnerError(f"{' '.join(args)}\n{said}",
                          gist=f"{' '.join(args)[:120]}: {last[:200]}")
    return done.stdout


# One state in adb's listing is more than a word. On Linux a device whose USB
# node this user may not open reads `no permissions (missing udev rules? user
# is in the plugdev group); see [http://developer.android.com/tools/device.html]`,
# and a split on whitespace made that a device in state `no` — which the
# message then repeated back as "state is no, expected device".
_NO_PERMISSIONS = re.compile(
    r"^no permissions(?P<detail>\s*(\([^)]*\))?\s*(;?\s*see \[[^\]]*\])?)")


def parse_devices(out: str) -> list[dict]:
    """`adb devices`, with or without -l, as serial, state, detail and props.

    A line is the serial, a tab and the state; with -l the serial is padded
    with spaces and `key:value` pairs follow the state. What adb prints
    before its header — `* daemon started successfully` — is not a device,
    and a carriage return is not part of a state: Windows ends every line
    with one.
    """
    lines = out.splitlines()
    for i, line in enumerate(lines):
        if line.strip().startswith("List of devices"):
            lines = lines[i + 1:]
            break
    found = []
    for line in lines:
        text = line.strip()
        if not text or text.startswith("*"):
            continue
        serial, _, rest = text.partition("\t" if "\t" in text else " ")
        rest = rest.strip()
        detail = ""
        m = _NO_PERMISSIONS.match(rest)
        if m:
            state, detail, rest = "no permissions", m.group("detail").strip(), rest[m.end():]
        else:
            state, _, rest = rest.partition(" ")
        if not state:
            continue
        props = dict(p.split(":", 1) for p in rest.split() if ":" in p)
        found.append({"serial": serial, "state": state, "detail": detail,
                      "props": props})
    return found


def devices() -> list[tuple[str, str]]:
    """(serial, state) for every device adb lists — see parse_devices."""
    return [(d["serial"], d["state"])
            for d in parse_devices(_run(["adb", "devices"], timeout=30))]


def pick_device(serial: str | None = None) -> str:
    """Picks a device, and explains what to do when there is nothing to pick.

    `serial` is `--device`, or `runner.device` when the flag is absent — the
    caller passes whichever was given. Without either, the one attached
    device in state `device` is the answer, and anything else is a sentence:
    none, several, or one that adb lists but cannot use.
    """
    found = parse_devices(_run(["adb", "devices"], timeout=30))
    if serial:
        for d in found:
            if d["serial"] == serial:
                if d["state"] != "device":
                    err = RunnerError(_state_hint(d["serial"], d["state"], d["detail"]))
                    err.why = ("states", [(d["serial"], d["state"], d["detail"])])
                    raise err
                return serial
        err = RunnerError(
            f"device {serial} is not among the connected ones: "
            f"{', '.join(d['serial'] for d in found) or 'none'}")
        err.why = ("missing", serial, [d["serial"] for d in found])
        raise err

    ready = [d["serial"] for d in found if d["state"] == "device"]
    if len(ready) == 1:
        return ready[0]
    if not ready:
        if not found:
            err = RunnerError(
                "adb sees no devices at all. Plug in a phone or start an "
                "emulator.")
            err.why = ("none",)
            raise err
        # The most common case with a real phone — and the fix is not ours.
        err = RunnerError("; ".join(_state_hint(d["serial"], d["state"], d["detail"])
                                    for d in found))
        err.why = ("states", [(d["serial"], d["state"], d["detail"]) for d in found])
        raise err
    raise SeveralDevices(ready)


# Said beside an install command `pinned` to a device: why the name is there.
PINNED_SAID = "`ANDROID_SERIAL` keeps the install off the other connected devices"


def named_device(cfg: Any, flag: str | None = None) -> str | None:
    """The device a person named to record on: `--device` (`flag`), else
    `runner.device`, which the start page writes to `local.yml`, else
    `ANDROID_SERIAL` in the environment. None where none is named: with one
    device attached, adb and Gradle reach it without a name."""
    if flag:
        return str(flag)
    if cfg is not None:
        from .config import ConfigError
        with contextlib.suppress(ConfigError):
            named = cfg.value(DEVICE)
            if named:
                return str(named)
    return os.environ.get("ANDROID_SERIAL") or None


def pinned(command: str, device: str | None) -> str:
    """`command` as a person copies it to install a build on `device`:
    `ANDROID_SERIAL=<serial>` in front, where one is named. Gradle's
    `install<Variant>` installs on every connected device unless
    `ANDROID_SERIAL` names one, as `adb` without `-s` refuses to choose.
    Unchanged where none is named."""
    if not device:
        return command
    import shlex
    return f"ANDROID_SERIAL={shlex.quote(device)} {command}"


# How adb names an emulator it started itself: `emulator-5554`, the console
# port in the name. The one rule for it everywhere — the start page's mark,
# the warning there, `collect`'s account and the suppress a gradle round
# passes — so that no two of them disagree about one device (#1390).
EMULATOR_PREFIX = "emulator-"
# The macrobenchmark's word for "this is an emulator", in the list of errors
# it refuses to run with unless told to suppress them.
EMULATOR_ERROR = "EMULATOR"
SUPPRESS = "-Pandroid.testInstrumentationRunnerArguments.androidx.benchmark.suppressErrors="


def is_emulator(serial: str | None) -> bool:
    """Whether adb names `serial` as an emulator. Timings recorded there do
    not describe a phone: the CPU, GPU and scheduler are the host's."""
    return bool(serial) and str(serial).startswith(EMULATOR_PREFIX)


def suppress_emulator(args: list[str]) -> tuple[list[str], bool]:
    """`runner.gradle_args` with `EMULATOR` among the errors the benchmark
    suppresses, and whether that took adding. A `suppressErrors` already
    there keeps its names and gets this one beside them: two of the
    property on one command line leave gradle the last, and the first's
    names would be lost."""
    out, added, found = [], False, False
    for arg in args:
        if arg.startswith(SUPPRESS):
            found = True
            names = [n.strip() for n in arg[len(SUPPRESS):].split(",") if n.strip()]
            if EMULATOR_ERROR not in names:
                names.append(EMULATOR_ERROR)
                added = True
            arg = SUPPRESS + ",".join(names)
        out.append(arg)
    if not found:
        out.append(SUPPRESS + EMULATOR_ERROR)
        added = True
    return out, added


def _state_hint(serial: str, state: str, detail: str = "") -> str:
    if state == "unauthorized":
        return (f"{serial}: debugging not authorised. The device screen should "
                f"be showing an 'Allow USB debugging?' prompt — accept it and "
                f"retry")
    if state == "offline":
        return (f"{serial}: device is offline. Usually cured by replugging the "
                f"cable or running `adb kill-server`")
    if state == "no permissions":
        return (f"{serial}: adb may not open this device"
                f"{f' — {detail}' if detail else ''}. On Linux that is the udev "
                f"rules: add one for the phone's USB vendor, replug the cable "
                f"and run `adb kill-server`")
    return f"{serial}: state is {state}, expected device"


def _join(parts: list[str]) -> str:
    """A command line the shell hands over word for word."""
    if os.name == "posix":
        import shlex
        return shlex.join(parts)
    return subprocess.list2cmdline(parts)


def installed(device: str, package: str, run: Callable[..., str] | None = None) -> bool:
    """Whether the package is on the device, by `pm path`.

    It prints a `package:` line for each of the app's APKs, and nothing for a
    package that is not there, exiting 1 then; `|| true` keeps that from
    reading as adb failing, which still stops everything as it should. Asked
    because nothing else does when `runner.activity` names the activity:
    `am start` of an app that is not installed prints an error and exits 0,
    and `collect` recorded five traces of the device and no app (#385).
    """
    out = (run or _run)(["adb", "-s", device, "shell", f"pm path {package} || true"],
                        timeout=60)
    return any(line.startswith("package:") for line in out.splitlines())


def _gradle_phone(device: str | None) -> str | None:
    """The phone a gradle round runs on, when adb can tell; else None (#524).

    The one named (`--device`, `runner.device`, `ANDROID_SERIAL`), else the
    one device adb lists ready. With several and none named, the connected
    task runs on each, and none is asked. Gradle mode does not need adb on
    PATH, so an adb that is not there, or that fails, is a phone not asked.
    """
    named = device or os.environ.get("ANDROID_SERIAL")
    if named:
        return named
    try:
        ready = [serial for serial, state in devices() if state == "device"]
    except RunnerError:
        return None
    return ready[0] if len(ready) == 1 else None


def _gradle_look(phone: str | None, package: str):
    """Before a gradle round: whether the app is on the phone, and the
    phone's power (screen.read); None for what could not be asked."""
    if not phone:
        return None, None
    from . import screen
    try:
        return installed(phone, package), screen.read(phone, _run)
    except RunnerError:
        return None, None


def _uninstalled(phone: str | None, package: str, had: bool | None,
                 log: Callable[[str], None], keeps: bool = False) -> None:
    """After a gradle round: an app that was on the phone before it and is
    not now, said (#524). Nothing is said when it was not there before: the
    round left the phone as it found it. `keeps` is a round whose
    gradle_args ask to keep its build installed (`keeps_installed`): the
    switch did not keep it, and that is said in place of adding it."""
    if not phone or not had:
        return
    try:
        if installed(phone, package):
            return
    except RunnerError:
        return
    advice = (f"-P{KEEP_INSTALLED}=true in runner.gradle_args did not keep it: the plugin keeps "
              f"a build that installed, from Android Gradle plugin 8.2 on." if keeps else
              f"-P{KEEP_INSTALLED}=true in runner.gradle_args keeps it installed "
              f"(Android Gradle plugin 8.2 and later).")
    log(f"  [!] {package} is no longer installed on {phone}: the connected test "
        f"task uninstalls the app it tested when it ends, passed or failed, and "
        f"the install that was there went with it, its data too. Install the app "
        f"again before a launch or command round; {advice}")


# The Android Gradle plugin's switch, from 8.2, for leaving the app and its
# test APK on the device after a connected test task. `collect` does not pass
# it: what is on the phone after a round is what the config's gradle_args
# say. `echolot scan` writes it into every list of gradle_args it drafts, in
# sight and taken out by deleting the line (#1170): a round that took the
# app away left the next launch, the agent and a look by hand nothing to open.
KEEP_INSTALLED = "android.injected.androidTest.leaveApksInstalledAfterRun"


def keeps_installed(section: dict) -> bool:
    """Whether a runner section's gradle_args keep the measured build on the
    phone after the round."""
    return any(arg.strip().lower() == f"-p{KEEP_INSTALLED}=true".lower()
               for arg in _listed(section, GRADLE_ARGS))


# --- the build on the phone against the markers in the code (#393) -------------

@dataclass(frozen=True)
class Planted:
    """The temporary markers in the code, which the build on the phone must have.

    `names` maps each to the files it is in, as `mark.planted` lists them.
    `install` is the step that puts them on the phone, in the words `mark
    --apply` ends with: "build and install the app with `./gradlew …`".
    """

    prefix: str
    names: dict[str, list[str]]
    install: str


# Run on the phone, where the build is. A marker's name is a string constant in
# the app's code, and every string there ends with a zero byte: `grep -z` reads
# one string at a time, and `-o` prints the name from the prefix to its end.
# What could make the answer wrong is put in the answer (`_build_names_read`).
# The first line hands the same grep a string whose answer is known; `unzip -l`
# counts each APK's code files; the last line is grep's exit status. A phone
# without unzip, a grep without -z, an APK the shell may not read: each reads
# as "could not tell", never as a build without the markers. Measured on an
# A51, Android 13: 30 MB of code in a large Kotlin app's APK, about 2 s.
#
# How grep ends what `-z -o` prints is its own (#907): toybox on Android, like
# GNU grep, ends each name with the zero byte it was read by, and BSD grep, on
# a Mac, with a line break. The reader takes either. The lines the script
# writes itself are kept apart from grep's: each APK's line is written before
# grep starts, not while it may hold half a name unwritten, and a line break
# ends grep's output and the test's before the next line.
_BUILD_NAMES = """\
printf 'x\\000\\021%secholot\\000y\\000' {prefix} | grep -a -z -o -E {pattern} | sed 's/^/echolot-selftest /'
echo
apks=$(pm path {package} 2>/dev/null | sed -n 's/^package://p')
for a in $apks; do
  echo "echolot-apk $(unzip -l "$a" 'classes*.dex' 2>/dev/null | tail -n 1)"
done
for a in $apks; do
  unzip -p "$a" 'classes*.dex' 2>/dev/null
done | grep -a -z -o -E {pattern}
printf '\\necholot-grep %s\\n' $?
"""

# Where one record of that answer ends: a zero byte, a line break, or the CR LF
# adb's older shell sent through a terminal. An empty record is nothing.
_RECORD_END = re.compile(r"\r\n|[\0\r\n]")


def build_names(device: str, package: str, prefix: str,
                run: Callable[..., str] | None = None) -> tuple[set[str] | None, str]:
    """Every name with the prefix in the code of the build on the device.

    None, with why, when the phone cannot say. Read on the phone rather
    than by the install's time against the files': a checkout or a
    formatter makes a file newer than a build that has its markers, an old
    APK installed late reads as new, and a time says nothing of a marker in
    a file the build leaves out.
    """
    import shlex

    script = _BUILD_NAMES.format(
        package=shlex.quote(package.split(":", 1)[0]), prefix=shlex.quote(prefix),
        pattern=shlex.quote(re.sub(r"([.\[\](){}*+?|^$\\])", r"\\\1", prefix) + ".*"))
    try:
        out = (run or _run)(["adb", "-s", device, "shell", script], timeout=180)
    except RunnerError as e:
        return None, f"the phone did not answer: {e.gist}"
    except UnicodeDecodeError:
        return None, "a name in the app's code is not text this can read"
    return _build_names_read(out, prefix)


def _build_names_read(out: str, prefix: str) -> tuple[set[str] | None, str]:
    """What `_BUILD_NAMES` printed: the names, or why they cannot be trusted.

    grep's own test is read first. An answer this misreads made every line
    after it wrong at once: on a phone whose grep ended the test's name with a
    zero byte, the APK's line was read as part of it, and the reason given was
    that `pm path` lists no APK (#907). What the test printed is in the reason.
    """
    names: set[str] = set()
    tested: str | None = None
    apks = files = 0
    status = None
    for record in _RECORD_END.split(out):
        if record.startswith("echolot-selftest "):
            tested = record[len("echolot-selftest "):]
        elif record.startswith("echolot-apk"):
            apks += 1
            m = re.search(r"(\d+)\s+files?\s*$", record)
            files += int(m.group(1)) if m else 0
        elif record.startswith("echolot-grep "):
            status = record[len("echolot-grep "):].strip()
        elif record.startswith(prefix):
            names.add(record)
    if tested != prefix + "echolot":
        printed = "nothing" if tested is None else repr(tested[:80])
        return None, (f"`grep` on the phone does not read the app's code the way this "
                      f"needs (handed a string whose answer is {prefix}echolot, it "
                      f"printed {printed})")
    if not apks:
        return None, "`pm path` lists no APK of the app"
    if not files:
        return None, "`unzip` on the phone lists no code in the app's APKs"
    if status is None:
        return None, ("the phone's answer stops before `grep` on the app's code said "
                      "how it ended")
    if status not in ("0", "1"):
        return None, f"`grep` on the phone ended with status {status} on the app's code"
    return names, ""


def unbuilt(device: str, package: str, planted: Planted,
            run: Callable[..., str] | None = None) -> tuple[list[str] | None, str]:
    """The code's markers the build on the device lacks; None, with why, when it cannot tell.

    A name the code puts together at run time is matched by its fixed start,
    the only part of it that is a string in the build.
    """
    from .mark import head

    names, why = build_names(device, package, planted.prefix, run)
    if names is None:
        return None, why
    lacking = []
    for name in planted.names:
        fixed = head(name)
        if name not in names and (fixed is None or not any(n.startswith(fixed) for n in names)):
            lacking.append(name)
    return sorted(lacking), ""


def _has_line(planted: Planted) -> str:
    n = len(planted.names)
    return (f"  the build on the phone has "
            f"{'the temporary marker' if n == 1 else f'all {n} temporary markers'} in the code")


def _unread_line(planted: Planted, why: str) -> str:
    """The set goes on as before, and `analyze` is what says it afterwards."""
    n = len(planted.names)
    return (f"  [!] whether the build on the phone has "
            f"{'the temporary marker' if n == 1 else f'the {n} temporary markers'} in the "
            f"code could not be read: {why}. `analyze` says so if the traces lack "
            f"{'it' if n == 1 else 'all of them'}")


def unbuilt_sentence(device: str, package: str, planted: Planted, lacking: list[str]) -> str:
    """Why a set stops before it records: the build on the phone lacks the code's markers."""
    n, k = len(planted.names), len(lacking)
    if n == 1:
        said = f"{_lacks(planted, lacking)}, {_where(planted, lacking)},"
        them, one = "it", "it"
    else:
        said = f"{_lacks(planted, lacking)} ({_where(planted, lacking)}),"
        them, one = ("it", "it") if k == 1 else ("them", "one")
    install = planted.install[:1].upper() + planted.install[1:]
    return (f"the build of {package} on {device} {said} so no trace of it would hold "
            f"{them}. {install}, then collect again. If a build made from this code still "
            f"lacks {one}, the file it is in is not part of that build, such as a test "
            f"source or another module or flavour: move the marker, or take it out "
            f"(`echolot mark --remove` takes out every marker).")


def _lacks(planted: Planted, lacking: list[str]) -> str:
    """`has none of the 3 temporary markers in the code`, `lacks 2 of the 7 …`."""
    n, k = len(planted.names), len(lacking)
    if n == 1:
        return "lacks the temporary marker in the code"
    if k == n:
        return f"has none of the {n} temporary markers in the code"
    return f"lacks {k} of the {n} temporary markers in the code"


def _where(planted: Planted, lacking: list[str], shown: int = 5) -> str:
    """`AGENTTMP_a in app/src/main/kotlin/A.kt`, for the first few, and how many more."""
    said = [f"{name} in {', '.join(planted.names[name])}" for name in lacking[:shown]]
    if len(lacking) > shown:
        said.append(f"{len(lacking) - shown} more")
    return "; ".join(said)


def started(activity: str, package: str) -> str:
    """The component `am start -n` takes, from what `runner.activity` holds.

    `pkg/Class` as it is, and a class's full name in the package, which is
    how `scan` writes the key: one line that holds for every variant, while
    the package differs by a suffix from one to the next (#816, #930). A name
    that starts with a dot is the manifest's shorthand, under the namespace
    and not the package, which a suffix makes two names: it is refused.
    """
    activity = activity.strip()
    if "/" in activity:
        return activity
    if activity.startswith("."):
        raise RunnerError(
            f"runner.activity: {activity} starts with a dot, which the manifest reads "
            f"under the app's namespace, and a package with a suffix is not that name. "
            f"Write the class's full name, or the component as `{package}/<the class>`.")
    return f"{package}/{activity}"


def resolve_activity(device: str, package: str, root: Path | None = None) -> str:
    out = _run(["adb", "-s", device, "shell", "cmd", "package",
                "resolve-activity", "--brief", package], timeout=60)
    activity = out.strip().splitlines()[-1].strip() if out.strip() else ""
    if "/" not in activity:
        raise RunnerError(
            f"could not determine the launcher activity for {package}. "
            f"Is the app installed? Otherwise set runner.activity explicitly.")
    # A package with more than one launcher activity has no single match,
    # and the platform answers with its own chooser,
    # `android/com.android.internal.app.ResolverActivity`. Taken as the app's,
    # every repeat started the chooser and measured nothing of the app.
    if activity.split("/", 1)[0] != package:
        raise RunnerError(several_launchers(device, package, activity, root))
    return activity


def launchers_on(device: str, package: str) -> list[str]:
    """The launcher activities the device has for `package`, as components.

    `cmd package query-activities` for MAIN and LAUNCHER in the package:
    each match prints its component on a line of its own, after a line of
    numbers with `--brief`. An Android that does not know the command, or
    any failure of it, is no list: the error it serves says what it can
    without one.
    """
    try:
        out = _run(["adb", "-s", device, "shell", "cmd", "package", "query-activities",
                    "--brief", "-a", "android.intent.action.MAIN",
                    "-c", "android.intent.category.LAUNCHER", package], timeout=60)
    except RunnerError:
        return []
    found: list[str] = []
    for line in out.splitlines():
        text = line.strip()
        if re.fullmatch(r"[\w.]+/[\w.$]+", text) and text.split("/", 1)[0] == package:
            full = component(text)
            if full and full not in found:
                found.append(full)
    return found


def several_launchers(device: str, package: str, answered: str, root: Path | None) -> str:
    """The error for a package the device has several launchers for: which
    they are, and the one the project's own manifest declares (#930).

    It used to say only that there were several. On a debug build with a
    leak detector the second is the detector's, and which of the two was the
    app's was left to whoever read the error, with no list to read it from.
    """
    found = launchers_on(device, package)
    ours: list[str] = []
    if root is not None and found:
        from . import scan
        try:
            app = scan.app_module(root, scan.Facts(root=str(root)))
        except OSError:
            app = None
        declared = set((app or {}).get("launcher_components") or [])
        ours = [c for c in found if c.split("/", 1)[1] in declared]
    said = f"{package} has more than one launcher activity, and the device answered with {answered}"
    if found:
        said += " instead of one of them: " + ", ".join(found)
    said += ". Set runner.activity to the one the scenario starts"
    if len(ours) == 1:
        cls = ours[0].split("/", 1)[1]
        said += (f": the project's own manifest declares {cls}, so `activity: \"{cls}\"` "
                 f"under `runner:`")
    return said + "."


# What `cmd package resolve-activity` prints of an activity, without
# `--brief`: `targetActivity=` is the class an alias stands for, `null` for
# an activity that is no alias.
_TARGET_SAID = re.compile(r"\btargetActivity=([\w.$]+)")


def alias_target(device: str, started: str | None, root: Path | None) -> str | None:
    """The activity `started` stands for, as a component, when it is an
    `<activity-alias>`; None when it is none, or when nothing says (#1007).

    An app whose launcher is an alias has `scan` write the alias, which is
    right: it is the component the launcher starts. The platform starts the
    activity behind it, and `am start -W` names that one, so a launch that
    ended where it started read as one the app had taken on to another
    activity by itself. The device says what the alias stands for, and the
    project's manifests say it where the device does not: any of them, a
    flavor's too, with a name that starts with a dot under the module's
    namespace.
    """
    if not started or "/" not in started:
        return None
    package, cls = started.split("/", 1)
    try:
        said = _run(["adb", "-s", device, "shell", "cmd", "package", "resolve-activity",
                     "-n", started], timeout=60)
    except RunnerError:
        said = ""
    m = _TARGET_SAID.search(said or "")
    if m and m.group(1) != "null":
        return component(f"{package}/{m.group(1)}")
    if root is None or not root.is_dir():
        return None
    from . import domains, mark
    for mf in domains.files_named(root, "AndroidManifest.xml"):
        text = mf.read_text(encoding="utf-8", errors="replace")
        target = manifest_aliases(text, mark.module_package(mark.module_dir_of(mf, root), text)).get(cls)
        if target:
            return f"{package}/{target}"
    return None


def manifest_aliases(manifest: str, namespace: str | None) -> dict[str, str]:
    """Each `<activity-alias>` of a manifest, by its full class name, and the
    full name of the activity it stands for. A name that starts with a dot,
    or has none, is under `namespace`, and is left out without one."""
    from . import mark

    def full(raw: str) -> str | None:
        if "${" in raw:
            return None
        if "." in raw.lstrip(".") and not raw.startswith("."):
            return raw
        return f"{namespace}.{raw.lstrip('.')}" if namespace else None

    out: dict[str, str] = {}
    for m in mark._ACTIVITY_OPEN.finditer(mark._XML_COMMENT.sub("", manifest)):
        if m.group("tag") != "activity-alias":
            continue
        name = mark._ANDROID_NAME.search(m.group("attrs"))
        target = mark._TARGET_ACTIVITY.search(m.group("attrs"))
        alias, behind = (full(name.group(1)) if name else None,
                         full(target.group(1)) if target else None)
        if alias and behind:
            out[alias] = behind
    return out


# A package name and an atrace category are both substituted between quotes in
# the protobuf text above. Nothing that could end the string early has any
# business being in either — a package name is dotted identifiers, a category
# is one word — so the answer is to refuse rather than to escape.
#
# The failure it prevents is the one the template's own comment names: a config
# that does not parse on the device turns every capture into a puzzle, and the
# message would be perfetto's, about a line number in a file nobody wrote.
_NAME_SHAPE = re.compile(r"^[A-Za-z0-9_.:\-]+$")


def trace_config(package: str, duration_ms: int, categories: list[str],
                 buffer_kb: int, environment: bool = True,
                 sampling_hz: int | None = None, compose_names: bool = False) -> str:
    """The device's trace config. `sampling_hz` adds callstack sampling at that rate,
    and `compose_names` the Perfetto SDK's events that name composables.

    The samples get a buffer the size of the main one: perfetto fills a
    buffer as it writes, so a cap nobody reaches costs nothing.
    """
    for what, value in [("project.package", package),
                        *(("runner.atrace_categories", c) for c in categories)]:
        if not _NAME_SHAPE.match(str(value)):
            raise RunnerError(
                f"{what}: {value!r} is not a name — the device's trace config "
                f"is a text format, and this would not parse there. Letters, "
                f"digits, dot, colon, dash and underscore.")
    lines = "\n".join(f'      atrace_categories: "{c}"' for c in categories)
    env = "".join(f'      ftrace_events: "{e}"\n' for e in ENVIRONMENT_EVENTS)
    return TRACE_CONFIG.format(
        package=package, duration_ms=duration_ms, categories=lines,
        buffer_kb=buffer_kb,
        environment=env if environment else "",
        sys_stats=SYS_STATS_SOURCE if environment else "",
        perf_buffer=PERF_BUFFER.format(buffer_kb=buffer_kb) if sampling_hz else "",
        perf=PERF_SOURCE.format(hz=sampling_hz) if sampling_hz else "",
    ) + (TRACK_EVENT_SOURCE if compose_names else "")


def sampling(section: dict, log: Callable[[str], None] = print) -> int | None:
    """`runner.sampling` as a rate in Hz, or None when it is off.

    Off unless set: `false` or no key at all. `true` is SAMPLING_HZ; a number
    is the rate itself. A rate above what Perfetto advises is recorded as
    asked, with a warning, since only the device can say whether it keeps up.
    """
    value = SAMPLING.read(section)
    if value is None or value is False:
        return None
    if value is True:
        return SAMPLING_HZ
    if not isinstance(value, (int, float)) or not 1 <= value < float("inf"):
        raise RunnerError(
            f"runner.sampling: {value!r} is not a rate. It is a number of Hz "
            f"in digits, {SAMPLING_HZ} being what `true` means, or `false` to "
            f"leave sampling off.")
    hz = int(value)
    if hz > SAMPLING_ADVISED_MAX_HZ:
        log(f"[!] runner.sampling: {hz} Hz is above the "
            f"{SAMPLING_ADVISED_MAX_HZ} Perfetto advises for Java and Kotlin "
            f"stacks. In the busiest stretches the device falls behind "
            f"unwinding them, and those samples arrive without a stack.")
    return hz


@dataclass(frozen=True)
class Ran:
    """A scenario command that ended well: how long it took, in seconds, and
    what it printed on each stream. A connected test task ends well with no
    test run when an APK did not install, and says so only in what it
    printed."""

    seconds: float
    out: str
    err: str


def keep_printed(path: Path | None, command: str, cwd: Path | None, out: str, err: str,
                 ended: str) -> None:
    """A command's whole output in a file of its own, under what ran, where,
    and how it ended: stdout, then stderr. A copy that cannot be written is
    lost and nothing else is: the round's own words still say the cause."""
    if path is None:
        return
    head = f"# {command}\n" + (f"# in {Path(cwd).resolve()}\n" if cwd is not None else "")
    body = (out or "") + ("\n" if out and not out.endswith("\n") else "") + (err or "")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{head}# {ended}; it printed this on stdout, then on stderr:\n\n{body}",
                        encoding="utf-8")
    except OSError:
        pass


class _Printed:
    """A command's two streams read as they come, each in a thread of its
    own: every line of stdout is handed to `heard` the moment it is printed,
    and both are whole once the command has ended. A pipe nobody reads fills
    up and stops the command, so both are read to their end whatever
    `heard` does with a line."""

    def __init__(self, proc: subprocess.Popen, heard: Callable[[str], None]):
        self.out: list[str] = []
        self.err: list[str] = []
        self._threads = [threading.Thread(target=self._read, args=(proc.stdout, self.out, heard), daemon=True),
                         threading.Thread(target=self._read, args=(proc.stderr, self.err, None), daemon=True)]
        for thread in self._threads:
            thread.start()

    @staticmethod
    def _read(stream, into: list[str], heard: Callable[[str], None] | None) -> None:
        with contextlib.suppress(OSError, ValueError):
            for line in stream:
                into.append(line)
                if heard is not None:
                    with contextlib.suppress(Exception):
                        heard(line.rstrip("\r\n"))

    def whole(self, within: float = 10.0) -> tuple[str, str]:
        """Both streams, once the command has ended: each thread is waited
        for until its pipe closes, a while at most, since a process the
        command left behind may hold it open."""
        for thread in self._threads:
            thread.join(within)
        return "".join(self.out), "".join(self.err)


def _wait(proc: subprocess.Popen, timeout: float, tick: Callable[[], None]) -> None:
    """Until `proc` ends, `tick` about every `TICK_S` on the way.
    `subprocess.TimeoutExpired` past `timeout`, as `communicate` raises it. A
    tick that fails is a word of progress missed, and the command goes on."""
    import time
    every = TICK_S
    deadline = time.monotonic() + timeout
    while True:
        left = deadline - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(proc.args, timeout)
        try:
            proc.wait(timeout=min(every, left))
            return
        except subprocess.TimeoutExpired:
            with contextlib.suppress(Exception):
                tick()


def run_command(command: str, timeout: float, knob: str = "runner.timeout_s",
                cwd: Path | None = None,
                env: dict[str, str] | None = None,
                keep: Path | None = None,
                watch: GradleWatch | None = None) -> Ran:
    """Lets something else drive the scenario while we record the trace.

    The command comes from the project's own config — the same level of trust
    as the gradle task next to it. Anything that can move the app goes here:
    adb input, uiautomator, maestro, your own script.

    `cwd` is where it runs. Gradle mode passes `runner.project_root`, because
    `./gradlew` is a path and a relative path means nothing until you say what
    it is relative to. Without it the wrapper resolved against wherever
    `echolot` happened to be started, which is the directory holding
    `echolot.yml` and need not be the one holding the app.

    `env` is laid over the environment the command inherits. `collect` puts
    the device there as ANDROID_SERIAL, which adb and gradle's connected
    tasks both read: the scenario's own `adb shell …` then reaches the device
    being recorded, rather than failing with "more than one device" the
    moment a second one is plugged in — `--device` or not.

    Two things about the timeout, both learned the hard way.

    It is a `RunnerError` like every other failure in this module. Left as
    subprocess's own exception it came out of `echolot collect` as a traceback
    — past the `except RunnerError` that exists to turn a device problem into
    a sentence — and `reflect` then filed it under "a traceback out of the CLI
    is a bug in echolot", which it was not.

    And it kills the scenario's whole process tree, not just the shell. With
    `shell=True` the child is `sh -c`; killing that leaves what it started —
    a gradle run, an adb shell driving the app — going into the next
    iteration, where it records over the trace we are recording.

    `keep` is a file for everything the command printed, however it ended
    (`keep_printed`): the error keeps the lines that matter, and a build's
    other thousands of lines are where the rest of a reason is.

    `watch` is told what the command prints while it runs, a line at a time,
    and is ticked about once a second until it ends (`GradleWatch`). Without
    it the output is read in one piece when the command ends.
    """
    import time
    started = time.monotonic()
    if cwd is not None and not Path(cwd).is_dir():
        raise RunnerError(
            f"runner.project_root: {cwd} is not a directory. That is where the "
            f"gradle task would have run, and the wrapper is found relative "
            f"to it.")
    # In a group of its own, the command is out of reach of the Ctrl-C a
    # terminal sends to the foreground group, of the SIGHUP it sends when it
    # is closed, and of the SIGTERM an agent's harness sends echolot. Each
    # way it ran on: a gradle run kept driving the device under the next
    # `collect`. All three reach the same cleanup as a timeout: SIGINT as the
    # KeyboardInterrupt Python raises, SIGTERM and SIGHUP as `SystemExit`.
    # One that comes while the command is being started is held until `proc`
    # is ours to kill.
    signals = orphans.Starting()
    try:
        proc = subprocess.Popen(
            command, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            # Read a line at a time, where a byte that is not text must not
            # stop the reading halfway through a round.
            text=True, errors="replace" if watch is not None else None,
            cwd=str(cwd) if cwd is not None else None,
            env={**os.environ, **env} if env else None,
            # POSIX only, and the reason the kill below can reach the whole tree.
            start_new_session=(os.name == "posix"))
    except BaseException:
        try:
            signals.started(exits=True)
        finally:
            signals.restore()
        raise
    printed: _Printed | None = None

    def rest() -> tuple[str, str]:
        """What it printed, once it was killed."""
        if printed is None:
            return proc.communicate()
        proc.wait()
        return printed.whole()

    try:
        signals.started(exits=True)
        if watch is not None:
            printed = _Printed(proc, watch.heard)
        if printed is None:
            out, err = proc.communicate(timeout=timeout)
        else:
            _wait(proc, timeout, watch.tick)
            out, err = printed.whole()
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        out, err = rest()
        keep_printed(keep, command, cwd, out, err, f"stopped after {timeout:g} s, still running")
        raise RunnerError(
            f"the scenario command was still running after {timeout:g}s and "
            f"was stopped:\n  {command[:300]}\n"
            f"Raise {knob} if it honestly takes that long.",
            gist=f"the scenario command was still running after {timeout:g}s "
                 f"and was stopped → raise {knob} if it honestly takes that long"
        ) from None
    except BaseException:
        _kill_tree(proc)
        out, err = rest()
        keep_printed(keep, command, cwd, out, err, "stopped before it ended")
        raise
    finally:
        signals.restore()
    keep_printed(keep, command, cwd, out, err,
                 f"exit code {proc.returncode} after {time.monotonic() - started:.0f} s")
    if proc.returncode != 0:
        failed = RunnerError(failure_message(command, proc.returncode, out, err),
                             gist=failure_gist(proc.returncode, out, err))
        failed.printed = (out or "", err or "")
        raise failed
    return Ran(time.monotonic() - started, out or "", err or "")


def _kill_tree(proc: subprocess.Popen) -> None:
    """The scenario and everything it started. Falls back to the shell alone.

    The group is killed twice, with the shell reaped in between. A kill that
    comes while the shell is forking can miss the child being born: on macOS
    a subshell outlived one kill in 5 of 2400 commands killed right after
    they started (#1229), which is when a signal held at the start is
    handled. Once the shell is reaped, its fork has finished, and the child
    is in the group the second kill reaches. Nothing then answers to the
    group's id but what is left of it: pids come round again only after the
    whole range has been used.
    """
    try:
        group = os.getpgid(proc.pid)
        os.killpg(group, signal.SIGKILL)
    except (OSError, AttributeError):
        proc.kill()
        return
    proc.wait()
    # Gone already (ESRCH), or zombies waiting to be reaped (EPERM on macOS).
    with contextlib.suppress(OSError):
        os.killpg(group, signal.SIGKILL)


def harvest(search_root: Path, since: float, out_dir: Path,
            name: str, before_copy: Callable[[], None] | None = None,
            wrote: Wrote | None = None) -> list[dict]:
    """Collects the traces a macrobenchmark wrote by itself.

    It drops them per iteration into an artifact directory whose path depends
    on the build variant and the device model — awkward to find by hand. We
    take everything that appeared after the run started.

    `before_copy` runs once there is something to copy and before the first
    copy lands: `collect` makes room there, by setting the previous set
    aside. A run that found nothing leaves that set where it was.
    """
    found = _written_since(search_root, since, out_dir)
    if found and before_copy is not None:
        before_copy()

    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for _when, src in found:
        # The same race as above, after the previous set was moved aside: a
        # trace gradle removed in between is skipped, and the numbering
        # counts the ones copied, so the set has no hole in it.
        try:
            data = src.read_bytes()
        except OSError:
            continue
        dst = out_dir / f"{name}_iter{len(results):03d}.perfetto-trace"
        if wrote is not None:
            wrote.file(dst)
        dst.write_bytes(data)
        results.append({"path": dst, "size": len(data), "source": src})
    return results


# What a macrobenchmark's trace is named: the endings `_written_since` looks
# for, and the ones a folder `keep_failed` filled holds.
TRACE_SUFFIXES = (".perfetto-trace", ".pftrace")


def _written_since(search_root: Path, since: float, out_dir: Path) -> list[tuple[float, Path]]:
    """The traces under `search_root` written at `since` or after, as
    `when.since` reads it, oldest first, each with its modification time.
    None of those under `out_dir`, where `collect` keeps its copies: the
    project's folder holds `.echolot/traces`, and the copies of a round that
    ended a moment before `since` are no trace of this one's.

    The time is read once and carried, rather than read again in a sort
    key. Gradle is still tidying up while this walks its output directory,
    and a file that goes away between the two reads took the whole
    `collect` with it — an OSError from a lambda, past the `except
    RunnerError` that exists to turn a device problem into a sentence.
    """
    try:
        kept = out_dir.resolve()
        ours = kept != search_root.resolve() and kept not in search_root.resolve().parents
    except OSError:
        ours = False
    found = []
    for suffix in TRACE_SUFFIXES:
        for path in search_root.rglob(f"*{suffix}"):
            try:
                if ours and path.resolve().is_relative_to(kept):
                    continue
                when = path.stat().st_mtime
            except OSError:
                continue
            if when_mod.since(when, since):
                found.append((when, path))
    found.sort()
    return found


def keep_failed(search_root: Path, since: float, out_dir: Path, name: str,
                account: dict, wrote: Wrote | None = None) -> tuple[Path | None, list[Path]]:
    """The traces a gradle round that failed wrote, copied beside the set
    rather than into it: into `<name>-failed-<when>/` in `out_dir`, each
    under the name the benchmark gave it, which names its test. The set
    before is not touched. Returns the folder and the copies; None and
    nothing when the round wrote no trace.

    The task's own output directory is no place to leave them: the next
    run of the task empties it before it writes anything.
    """
    import time

    found = _written_since(search_root, since, out_dir)
    if not found:
        return None, []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    folder = out_dir / f"{name}-failed-{stamp}"
    n = 1
    while folder.exists():
        n += 1
        folder = out_dir / f"{name}-failed-{stamp}-{n}"
    # A trace that cannot be read or written is left out, as `harvest`
    # leaves it: what the round failed for is the sentence, not this.
    kept = []
    try:
        folder.mkdir(parents=True)
    except OSError:
        return None, []
    for _when, src in found:
        # Two devices write two traces of one name, one in each device's
        # folder.
        dst = folder / src.name
        k = 1
        while dst.exists():
            k += 1
            dst = folder / f"{src.stem}-{k}{src.suffix}"
        try:
            dst.write_bytes(src.read_bytes())
        except OSError:
            continue
        recording.write(dst, account)
        kept.append(dst)
        # The task's own copy, now a second one of what is kept: the next
        # run of the task empties its folder, and until then it is a
        # leftover of this round (#1392).
        if wrote is not None:
            wrote.built(src)
    if not kept:
        with contextlib.suppress(OSError):
            folder.rmdir()
        return None, []
    return folder, kept


# What `collect` names a trace it wrote, read back by set_aside to tell
# whose a file is.
_ITERATION = re.compile(r"^(?P<scenario>.+)_iter\d+\.perfetto-trace$")
# A recording `collect` set aside as not cold (#523, `_aside_path`).
_ASIDE = re.compile(r"^(?P<scenario>.+)_iter\d+-(?:warm|hot|relaunch|not-cold)(?:-\d+)?"
                    r"\.perfetto-trace$")


def recorded_as(trace: str | Path) -> str | None:
    """The scenario `collect` recorded `trace` as: what its account says,
    else what its name says (`coldStart_iter000.perfetto-trace`), else None
    for a trace named by someone else.

    The name is the fallback for a set recorded before the account kept the
    scenario. A name is only read as `collect` writes it, so a file a person
    named `my_iter3_test.perfetto-trace` says nothing.
    """
    said = recording.kept(trace, "scenario")
    if isinstance(said, str) and said:
        return said
    m = _ITERATION.match(Path(trace).name) or _ASIDE.match(Path(trace).name)
    return m.group("scenario") if m else None


def set_aside(out_dir: Path, name: str,
              log: Callable[[str], None] = print) -> Path | None:
    """Moves an existing set of `<name>_*` traces out of the way.

    The set before a change is the baseline the whole hunt compares against,
    and it is the first thing lost: a re-record writes the same file names.
    So a previous set is never overwritten — it moves into a sibling
    directory stamped with when it was recorded, and the log says where.
    Returns that directory, or None when there was nothing to move.

    Everything of this scenario moves, not only what `collect` itself wrote.
    It used to take `<name>_iter*` alone, and a probe capture a setup had
    saved beside them — `coldStart_probe_2026-09-05.perfetto-trace` — stayed
    behind through every later round. The documented
    `analyze .echolot/traces/*.perfetto-trace` then merged it with each fresh
    set: medians across four traces of two different sittings, one detector
    row coming from the stray file alone, and a report reading `Runs: 4`
    after a `collect` that had just recorded three.

    Traces of another scenario are still left alone. A project that records
    `coldStart` and `scroll` into one directory keeps both, and re-recording
    one must not sweep away the other — including a scenario whose name only
    begins with this one's. The `<name>_*` glob took `startup_warm_*` along
    with `startup_*`, so re-recording `startup` moved the warm set as well.
    A file now belongs to the longest scenario name it begins with, among
    this one and every scenario that has `_iterNNN` traces here:
    `startup_warm_iter000` is `startup_warm`'s, and so is a probe saved as
    `startup_warm_probe_…`, while `startup_probe_…` is still `startup`'s.
    """
    import time

    traces = sorted(out_dir.glob("*.perfetto-trace")) if out_dir.exists() else []
    scenarios = {name} | {m.group("scenario") for p in traces
                          if (m := _ITERATION.match(p.name))}

    def owner(p: Path) -> str | None:
        return max((s for s in scenarios if p.name.startswith(f"{s}_")),
                   key=len, default=None)

    existing = [p for p in traces if owner(p) == name]
    if not existing:
        return None
    newest = max(p.stat().st_mtime for p in existing)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(newest))
    aside = out_dir / f"{name}-{stamp}"
    n = 1
    while aside.exists():
        n += 1
        aside = out_dir / f"{name}-{stamp}-{n}"
    aside.mkdir(parents=True)
    for p in existing:
        p.rename(aside / p.name)
        # What `collect` kept beside it goes with it: left behind, it would
        # be the account of a trace that is no longer there, and the next
        # one of that name would take it for its own until overwritten.
        kept = recording.sidecar(p)
        if kept.exists():
            kept.rename(aside / kept.name)
    log(f"previous run set aside: {len(existing)} trace(s) → {aside}/")
    return aside


# --- what collect kept beside a trace, read back for analyze -----------------
#
# Whether `runner.cooldown` was on, and how warm the device was before each
# repeat, are facts of the recording that the trace does not hold. The report
# told a reader to "let it cool and record again" after a set that had cooled
# to 35 °C before every repeat and throttled all the same (#522). `collect`
# keeps them in the account beside each trace (recording.py).
def launch_record(trace: Path) -> dict | None:
    """How the repeat that recorded `trace` started, as `collect` kept it
    beside the trace (#619); None for a trace it did not record, or recorded
    before it kept this.

    `repeat` and `attempt` (2 and on: recorded again), `state` (`COLD`,
    `WARM`, `HOT`; None in command mode), `total_time_ms` from `am start -W`,
    `cold` (True: stopped, and the launch said COLD; False: stopped, and the
    process was running again by the start; None: nothing to judge by),
    `notes`, the lines `collect` said under the repeat's own, and
    `no_launch`, True for a repeat that started nothing because nothing
    stopped the app before it (#593, #856), absent otherwise.

    The output of a `collect` is cut by whoever reads it, and with the lines
    went the only record of which repeats were cold: an agent that had piped
    it through `tail` recorded the whole round again to read them back.
    """
    rec = recording.kept(trace, "launch")
    return rec if isinstance(rec, dict) else None


def markers_in_build(trace: Path) -> list[str] | None:
    """The temporary markers `collect` found in the build on the phone before it
    recorded `trace`; None when it did not look, or found some missing (#536)."""
    names = recording.kept(trace, "markers_in_build")
    return [str(n) for n in names] if isinstance(names, list) else None


def cooldown_record(trace: Path) -> dict | None:
    """What `collect` kept about the cooldown of the repeat that recorded `trace`.

    `{"on": True, "max_c", "sensor", "before_c"}` when it was on, `{"on": False}`
    when collect recorded the trace with it off, None when nothing says: a
    trace from gradle mode, from an older echolot, or recorded by hand.
    """
    unknown = object()
    cooldown = recording.kept(trace, "cooldown", unknown)
    if cooldown is unknown:
        return None
    if not isinstance(cooldown, dict):
        return {"on": False}
    before = cooldown.get("before_c")
    return {"on": True, "max_c": cooldown.get("max_c"), "sensor": cooldown.get("sensor"),
            "before_c": before if isinstance(before, (int, float)) else None}


RESET_POLICIES = ("force-stop", "none")


def reset_policy(section: dict, log: Callable[[str], None] = print) -> str:
    """What happens to the app between iterations — the value collect uses.

    `force-stop` (cold, the default) or `none`, which resets nothing. A
    force-stop sends the app to the background first and waits for its
    process to be gone after (see _stop). `none` is not a warm start: in
    launch mode the app is still in front from the repeat before, `am start
    -W` has nothing to start, and only the first repeat measures one.
    Anything else used to be announced as force-stop and run as none:
    `cmd_collect` printed "Using force-stop." while the loop here stopped the
    app on the exact string only, so a typo — `force_stop`, or an empty value
    — measured no start under a cold start's name. Decided once, here, and
    what is announced is what runs.

    `pm clear` is not on the list on purpose: it changes the scenario rather
    than repeating it. A cold start with an empty database and a user's cold
    start are different things.
    """
    value = RESET_POLICY.read(section)
    if value in RESET_POLICIES:
        return value
    shown = "(empty)" if value in (None, "") else value
    log(f"[!] runner.reset_policy: {shown} is not supported. Available: "
        f"force-stop (cold) and none (nothing between repeats). Using force-stop.")
    return "force-stop"


def _positive(section: dict, declared: Key) -> int:
    """A size or a duration from the runner section, as a whole number.

    `int(...)` used to be the whole check, and `duration_ms: 12s` came out of
    `collect` as a ValueError traceback. The unit is in the key's name, so
    the value is digits alone.
    """
    value = declared.read(section)
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not 1 <= value < float("inf")):
        raise RunnerError(
            f"{declared.dotted}: {value!r} is not a positive number. The unit is "
            f"in the name; the value is digits alone.")
    return int(value)


def _listed(section: dict, declared: Key) -> list[str]:
    """A list from the runner section, where one string is a list of one.

    `gradle_args: "-P…"` written without brackets used to go into the
    command a character at a time, each separated by a space.
    """
    value = declared.read(section) or []
    return [str(v) for v in value] if isinstance(value, (list, tuple)) else [str(value)]


# --- the first launch since the app was installed (#1130) ----------------------
#
# A field run of 0.19.0 installed each build with `adb install -r` and
# recorded five launches straight after: in every round the first was 300–400
# ms slower than the four after it (1,569 ms against 1,259–1,270, and 1,111
# against 681–781), and `collect` put the spread down to the device. The
# phone says when the app was installed, and the run log says when echolot
# last launched it: where no launch came after the install, repeat 1 is the
# first since, and the round says so. `runner.warmup` launches the app that
# many times before the round without recording them.

def warmup(section: dict) -> int:
    """`runner.warmup`: how many launches before the round go unrecorded."""
    value = WARMUP.read(section)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RunnerError(
            f"{WARMUP.dotted}: {value!r} is not a number of launches. 0 for none, "
            f"1 or more in digits.")
    return value


@dataclass(frozen=True)
class Installed:
    """When the app on the phone was installed or last updated: `at` on this
    computer's clock, `said` as the phone printed it, in its own time zone."""

    at: float
    said: str


# What `dumpsys package` prints of the package's last install, and the phone's
# clock in the same format, so that the two are read against each other
# without a time zone: the dump's time is the phone's local time.
_LAST_UPDATE = re.compile(r"^\s*lastUpdateTime=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s*$", re.MULTILINE)
_PHONE_NOW = re.compile(r"^now=(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\s*$", re.MULTILINE)


def parse_installed(text: str, now: float) -> Installed | None:
    """The install `installed_at` read, with `now` this computer's clock at
    the read; None when the dump or the phone's clock said nothing."""
    from datetime import datetime

    last, phone = _LAST_UPDATE.search(str(text or "")), _PHONE_NOW.search(str(text or ""))
    if last is None or phone is None:
        return None
    stamp = "%Y-%m-%d %H:%M:%S"
    ago = (datetime.strptime(phone.group(1), stamp)
           - datetime.strptime(last.group(1), stamp)).total_seconds()
    return Installed(at=now - max(ago, 0.0), said=last.group(1))


def installed_at(device: str, package: str,
                 run: Callable[..., str] | None = None) -> Installed | None:
    """When `package` was installed on `device`, or None where the phone does
    not say. Never fails the round: it is a sentence, not a measurement."""
    import shlex
    import time

    app = shlex.quote(package)
    try:
        text = (run or _run)(["adb", "-s", device, "shell",
                              f"dumpsys package {app} | grep -e 'lastUpdateTime='; "
                              f"echo \"now=$(date '+%Y-%m-%d %H:%M:%S')\"; true"],
                             timeout=60)
    except Exception:  # whatever adb did, the round does not depend on it
        return None
    return parse_installed(text, time.time())


def last_launch(runs: list[dict], package: str) -> float | None:
    """When echolot last launched `package`, as the run log knows it: the
    `launched` a `collect` notes (`{"package", "at"}`), and for a `collect`
    from before it noted that, the end of any one that ended well. None
    when the log knows no launch."""
    from datetime import datetime

    last = None
    for run in runs:
        if not isinstance(run, dict) or run.get("cmd") != "collect":
            continue
        facts = run.get("facts") if isinstance(run.get("facts"), dict) else {}
        launched = facts.get("launched")
        at = None
        if isinstance(launched, dict):
            if launched.get("package") == package and _number(launched.get("at")):
                at = float(launched["at"])
        elif run.get("exit") == 0 and isinstance(run.get("ts"), str) and _number(run.get("ms")):
            try:
                at = datetime.fromisoformat(run["ts"]).timestamp() + run["ms"] / 1000
            except ValueError:
                at = None
        if at is not None and (last is None or at > last):
            last = at
    return last


def log_began(runs: list[dict]) -> float | None:
    """When the run log's first line was written, the earliest `ts` it
    holds: from then on, every launch echolot made is in it (#1307). None
    for a log with no line that says when."""
    from datetime import datetime

    first = None
    for run in runs:
        if not isinstance(run, dict) or not isinstance(run.get("ts"), str):
            continue
        try:
            at = datetime.fromisoformat(run["ts"]).timestamp()
        except ValueError:
            continue
        if first is None or at < first:
            first = at
    return first


def _number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def first_since_said(installed: str, maybe: bool = False) -> str:
    """The words for a repeat that was the first launch since the install;
    `maybe` where only echolot is known not to have launched it since: a
    person can have opened it by hand (#1307)."""
    if maybe:
        return (f"repeat 1 may be the first launch since the app was installed at "
                f"{installed}, as echolot has not launched it since, and such a "
                f"launch is often slower")
    return (f"repeat 1 is the first launch since the app was installed at "
            f"{installed}, and is often slower")


def collect(package: str, out_dir: Path, iterations: int,
            section: dict | None = None,
            device: str | None = None,
            name: str = "run",
            log: Callable[[str], None] = print,
            on_set_aside: Callable[[Path], None] | None = None,
            progress: Callable[..., None] | None = None,
            planted: Planted | None = None,
            check_first: Callable[[Path], tuple[str | None, str | None]] | None = None,
            gradle_log: Path | None = None,
            check_unmeasured: Callable[[Path], str | None] | None = None,
            check_failed: Callable[[list[Path]], str | None] | None = None,
            last_launch: float | None = None,
            on_launch: Callable[[float], None] | None = None,
            log_began: float | None = None,
            ) -> list[dict]:
    """N repeats of a scenario. The mode decides who drives it.

    launch  — we do: HOME, force-stop, and launch the activity. Cold start.
    command — someone else's command; we record the trace around it.
    gradle  — the macrobenchmark writes traces itself, we only collect them.

    Whatever can be checked is checked before anything is touched: the mode
    and what it needs, the numbers, the trace config, the device. A set
    already in out_dir is set aside, never overwritten (see set_aside), and
    only once the first new trace is about to take its place. It used to move
    first thing, so a collect that failed at once — no device, a typo in the
    mode — still emptied .echolot/traces of the set the next report was to
    be compared against, and a gradle build that failed after ten minutes
    did the same. `on_set_aside` is handed the directory that set went to,
    when there was one — the caller files it under the investigation it
    belongs to. Without it the return value was dropped here and a
    multi-round hunt kept no record of the rounds it reasoned from.

    `device` is `--device`, else `runner.device`. Launch and command modes
    pick with it (see pick_device), and a command-mode scenario gets the
    device it picked as ANDROID_SERIAL. Gradle picks for itself; a device
    named here reaches it as ANDROID_SERIAL too.

    `progress` is told where the run stands — `done` out of `iterations`
    once per iteration where we drive them; where the macrobenchmark does,
    whether its task is building or on the phone, and there how many traces
    it has written so far (`GradleWatch`). See `Progress`.

    `planted` is the temporary markers in the code, when it has any. Launch
    and command modes record the build on the phone, and a set from one
    that lacks them holds none of them: it stops before it records (#393).
    In command mode the scenario may install the app itself, so a build
    found lacking is read again after the first repeat, and the set stops
    there. Gradle mode builds the app from the code and is not asked.

    `gradle_log` is where a gradle round keeps everything its task printed
    (`GRADLE_LOG` beside the config, from `collect`); an error of the round
    names it.

    `check_first` reads the first repeat's trace in launch and command modes
    and says whether the scenario got where it was going (#536): `(stop,
    note)`, a reason the round stops for, or a line worth saying. A round
    whose app drew no frame, or whose end never closed, used to be recorded
    whole and accepted, and only `analyze` said so, as a build too old for
    its markers. That trace is read before it takes the set's first name: it
    waits in a folder of its own beside the set (`.<name>-first`), and the
    set before moves once the check lets the trace in. Pulled under its name
    with the set before moved for it, a round that then stopped had emptied
    .echolot/traces of that set all the same, and filed it as a round the
    investigation never got to follow (#857).

    `check_unmeasured` reads the trace of a repeat after the first whose
    `am start -W` measured no start after a stop, with the screen on and
    unlocked, and says what it holds in place of "this trace may hold
    none", or None to leave that line (#1159): an app that crashed while it
    started, said as `analyze` says it. The repeat is kept and the round
    goes on, as for any such repeat; `analyze` leaves it out of the set.
    The first repeat has `check_first`, and a repeat that started is read by
    neither.

    `check_failed` reads the traces a gradle round kept of a test that
    failed, and says in a line whether the app reached the scenario's end in
    them, or None to say nothing (`gradle_failed`). It is called for such a
    round only: one that passed reads no trace more.

    `last_launch` is when echolot last launched the app, as the run log
    knows it (`last_launch`), None when it knows none; `on_launch` is told
    the time of each launch the round makes, its warm-up ones included, for
    the run log to know the next time (#1130). In launch mode an app
    installed after that last launch makes repeat 1 the first since, which
    the round's header says and the repeat's account keeps
    (`first_since_install`), unless `runner.warmup` launches it first.
    `log_began` is when the run log's first line was written (`log_began`):
    where the log knows no launch, an app installed after it was launched by
    nothing in echolot since, and repeat 1 may be the first since (#1307).

    Returned: every recording made, in order. In launch and command modes
    with a stop between repeats, one whose app was running again by its start
    carries `aside`: it was kept under a name of its own and its repeat
    recorded again (#523), and the caller leaves it out of the set. How each
    repeat started is kept beside its trace (`launch_record`, #619).
    `progress` is told the names of those set aside as `not_cold`, so that
    an interrupt can name them (#860).

    Launch and command modes go in four steps, each with its own inputs
    (#996): `prepare` checks the round and reads the device once, before
    anything is touched; `record_one` records one repeat; `judge` says
    whether it counts, and why not; `keep_or_set_aside` gives its trace a
    name in the set or beside it. This is the loop over them.
    """
    import time

    from . import composenames, power, stabilize

    section = section or {}
    mode = str(MODE.read(section))
    # The device's state is checked with the rest of the section, before
    # anything is touched: a typo in `cooldown` stops here, not after a build.
    settle = stabilize.wanted(section)
    names = composenames.wanted(section)
    recompose = composenames.recompose_wanted(section)
    under = power.floor(section)
    tell = progress or (lambda **kw: None)
    tell(scenario=name, mode=mode, started=time.time(), pid=os.getpid(),
         iterations=None if mode == "gradle" else iterations, done=0,
         out=str(out_dir.absolute()))
    # What the round writes, as it writes it, for what it leaves when it
    # ends badly (#1392).
    wrote = Wrote(tell)

    moved = False

    def make_room() -> None:
        nonlocal moved
        if not moved:
            moved = True
            aside = set_aside(out_dir, name, log)
            if aside is not None and on_set_aside is not None:
                on_set_aside(aside)

    if mode == "gradle":
        return _gradle_round(package, out_dir, section, device, name, log,
                             settle=settle, under=under, tell=tell, make_room=make_room,
                             gradle_log=gradle_log, check_failed=check_failed, wrote=wrote)

    p = prepare(package, section, iterations, device=device, name=name,
                names=names, under=under, planted=planted, log=log,
                last_launch=last_launch, log_began=log_began)
    launched = on_launch or (lambda at: None)
    # Every repeat records into the one file on the phone, and pulls and
    # removes it; a round stopped or failed in between leaves it there.
    wrote.phone(p.device, DEVICE_TRACE)

    # Every recording, in the order made: the set's, and those set aside as
    # not cold (`aside`), which the caller counts and leaves out.
    results = []
    # A repeat the app was stopped for and that started warm all the same is
    # set aside, out of the set, and recorded again (#523). The set gets as
    # many recordings more as it has repeats, and no more: a device that
    # starts the app again after every stop would be recorded forever. Past
    # them, a repeat that is not cold leaves the set one cold start short.
    spare = iterations if p.reset == "force-stop" else 0
    kept = again_used = short = 0
    checked = False
    # Composable names go on after the device is held still and off before
    # it is put back, so that the app is the last thing touched and the
    # first thing restored.
    # A set that stops nothing between repeats is not stopped for its names
    # either: the scenario finds the app where it was left.
    switched = (composenames.Names(package, p.device, run=_run, log=log,
                                   stays=p.reset == "none", noted=wrote.phone,
                                   recompose=recompose) if names
                else contextlib.nullcontext())
    # Where the set's first trace waits for `check_first` (#857), swept away
    # however the round ends: a stop, an error, Ctrl-C in the middle of it.
    first = out_dir / f".{name}-first"
    wrote.file(first)
    stages = Stages(tell)
    with stabilize.Settled(section, p.device, run=_run, log=log, notify=tell) as settled, \
            switched, _swept(first):
        # The stages every repeat of this round goes through, for the page
        # to list before they come.
        tell(stages=[s for s, on in ((STOP, p.reset == "force-stop"), (COOL, settled.cooldown is not None),
                                     (TRACE, True), (OPEN if p.mode == "launch" else RUN, True),
                                     (RECORD, True), (SAVE, True)) if on])
        if settled.cooldown is not None and p.reset == "force-stop":
            log("  the app is stopped before each wait, and stopped again if it "
                "is running by the recording")
        # The launches before the round, made with the device as the round
        # has it and recorded by nothing (#1130).
        for k in range(p.warmup):
            warm_up(p, k, log)
            launched(time.time())
        # Which recording of the repeat this is: 2 and on, recorded again.
        attempt = 0
        while kept + short < iterations:
            # Which repeat of the set this is, counted over every one it had:
            # a repeat the spent re-recordings left short is one of them, and
            # counted with the kept alone, the next recording was taken for
            # the same repeat again, a fifth recording of repeat 1 after the
            # line that said none was left, and the last never came (#858).
            i = kept + short
            attempt += 1
            # The set's names run on without a gap: a recording set aside
            # leaves its name to the one that records the repeat again, and
            # a repeat left short leaves it to the next.
            out = out_dir / f"{name}_iter{kept:03d}.perfetto-trace"
            repeat = record_one(p, settled, i, attempt, log, stages)
            launched(time.time())
            # The round's first recording is its first launch: the first
            # since the install where nothing launched the app after it.
            if not results:
                repeat.first_since = p.first_since
            verdict = judge(repeat)
            if verdict.outcome == "stop":
                # Stopped before the trace takes a name: the recording is
                # left on the phone no longer.
                _run(["adb", "-s", p.device, "shell", "rm", "-f", DEVICE_TRACE])
                raise RunnerError(verdict.reason)
            # The set's first trace, read before it takes its name: pulled
            # beside the set, and the set before stays until the check lets
            # the trace in (#857).
            checking = (verdict.outcome == "keep" and not checked
                        and check_first is not None)
            info = keep_or_set_aside(repeat, verdict, out, first if checking else None,
                                     make_room, log,
                                     look=None if checking else check_unmeasured, wrote=wrote,
                                     take=switched.take if names else None)
            results.append(info)
            if verdict.outcome == "aside":
                stages.again()
                tell(not_cold=[r["path"].name for r in results if r.get("aside")])
                if again_used < spare:
                    again_used += 1
                    log(f"      set aside, out of the set: repeat {i + 1} is recorded "
                        f"again ({again_used} of the {spare} re-recordings the set "
                        f"is given)")
                else:
                    short += 1
                    # The next recording is the next repeat's, its first.
                    attempt = 0
                    log(f"      set aside, out of the set; the {spare} re-recordings "
                        f"the set is given are spent, so it ends one cold start short")
                continue
            kept += 1
            attempt = 0
            # One look at the first trace before the rest are recorded: a
            # round in which the scenario never reached its screen stops here,
            # with the phone still in hand (#536). The first trace of the
            # set, not a recording set aside before it.
            if checking:
                checked = True
                verdict = judge(repeat, look=check_first(info["path"]))
                if verdict.outcome == "stop":
                    # The trace goes with its folder, and the set before was
                    # never moved: .echolot/traces is as the round found it.
                    raise RunnerError(verdict.reason)
                # Let in: the set before makes room, and the trace and its
                # account take the set's first name.
                make_room()
                pulled = info["path"]
                wrote.file(out)
                pulled.replace(out)
                recording.sidecar(pulled).replace(recording.sidecar(out))
                info["path"] = out
                if verdict.said:
                    log(f"      [!] {verdict.said}")
                    recording.write(out, repeat_facts(repeat, verdict))
            # Where this launch ended, for the next repeat's line (#909).
            # Kept only now: the look above judges this repeat again.
            if p.mode == "launch":
                p.ended_before = repeat.info.get("activity")
            stages.kept(cooled_as(repeat.waited, repeat.cooldown,
                                  settled.cooldown.timeout_s if settled.cooldown is not None else None))
            tell(done=kept)
    if not kept:
        # Every recording set aside: nothing to hand on as a set, and the
        # traces are where the system's doing is to be read.
        aside = ", ".join(r["path"].name for r in results)
        raise RunnerError(
            f"none of the {len(results)} recordings started cold: the app was "
            f"stopped before each, and its process was running again by its start "
            f"every time. They are set aside in {out_dir}: {aside}. "
            f"`{proc_starts(p.device)}` says what the system started it for; "
            f"to read these starts as they are, analyze those traces by name.",
            gist=f"none of the {len(results)} recordings started cold: the app's "
                 f"process was running again by each start")
    return results


def _few(names: list[str], at_most: int = 10) -> str:
    more = f", and {len(names) - at_most} more" if len(names) > at_most else ""
    return ", ".join(names[:at_most]) + more


def gradle_failed(error: RunnerError, root: Path, since: float, out_dir: Path, name: str,
                  account: dict,
                  look: Callable[[list[Path]], str | None] | None = None,
                  wrote: Wrote | None = None) -> RunnerError:
    """A gradle round that failed, said with what its tests did and where
    the traces they wrote went.

    A test that failed, by the result files the task wrote
    (testresults.py), is the cause: its name and the first line of what it
    threw lead the gist, ahead of anything picked out of the console, and
    a failure this tool knows gets its fix from what the test threw as
    well. The traces the round wrote are kept beside the set
    (`keep_failed`) and listed by the test that wrote them. Under a test
    that failed goes what `look` says of its kept traces, the scenario's end
    reached in them or not, and the error carries each such line
    (`reached`); a test that passed, or whose verdict no result file gives,
    has its traces read by nothing here.
    """
    from . import testresults
    from .uninit import _shown_under

    ran = testresults.read(root, since)
    folder, kept = keep_failed(root, since, out_dir, name, account, wrote)
    reached: list[dict[str, str]] = []
    message, gist = str(error), error.gist
    out, err = error.printed or ("", "")
    if ran.failed:
        first = ran.failed[0]
        more = f" (and {len(ran.failed) - 1} more)" if len(ran.failed) > 1 else ""
        theirs = hints("\n".join(c.failure or "" for c in ran.failed))
        console = _fixes(failure_lines(out, err), out, err) if error.printed else []
        said = f"{first.label} failed{more}: {first.thrown}"
        gist = " → ".join([said if len(said) <= 200 else said[:199] + "…",
                           *dict.fromkeys(theirs + console)])
        files = ", ".join(_shown_under(f, root) for f in ran.files)
        message += (f"\nthe tests, as {files} has them: {len(ran.failed)} of "
                    f"{len(ran.cases)} failed")
        for case in ran.failed[:10]:
            message += f"\n  {case.label} failed: {case.thrown[:300]}"
        if len(ran.failed) > 10:
            message += f"\n  and {len(ran.failed) - 10} more"
        if ran.passed:
            message += f"\n  passed: {_few([c.label for c in ran.passed])}"
        message += "".join(f"\n→ {fix}" for fix in theirs if fix not in console)
    if folder is not None:
        verdicts = {c.traces: "failed" if c.failure is not None else "passed"
                    for c in ran.cases}
        by_test: dict[str, int] = {}
        for path in kept:
            test = testresults.written_by(path)
            by_test[test] = by_test.get(test, 0) + 1
        message += (f"\nnot collected: the {len(kept)} traces the round wrote are kept "
                    f"beside the set, in {folder}/, and the set before stays where it was")
        for test, n in sorted(by_test.items()):
            verdict = f", its test {verdicts[test]}" if test in verdicts else ""
            message += f"\n  {test}: {n}{verdict}"
            said = (look([p for p in kept if testresults.written_by(p) == test])
                    if look is not None and verdicts.get(test) == "failed" else None)
            if said:
                message += f"\n    {said}"
                reached.append({"test": test, "said": said})
        example = next((t for t in sorted(by_test) if verdicts.get(t) == "passed"),
                       min(by_test))
        message += (f"\n  one test's traces are read by name: echolot analyze "
                    f"{folder}/{example}_iter*.perfetto-trace")
    failed = RunnerError(message, gist=gist)
    failed.printed = error.printed
    failed.kept = folder
    failed.reached = reached or None
    return failed


def nothing_written(root: Path, ran: Ran) -> RunnerError:
    """A gradle round that ended well and wrote no trace, said with the cause
    its output names. An APK that did not install is one: the connected test
    task says so among the rest of what it prints, runs no test, and still
    ends well. Without one, what to check."""
    missed = not_installed(ran.out, ran.err)
    if missed is None:
        return RunnerError(
            f"gradle finished but no new traces appeared under "
            f"{root.resolve()}. Check that the task really is a "
            f"macrobenchmark, that it actually ran, and that "
            f"runner.project_root points at the project that wrote them.")
    what = f"`{missed.apk}`" if missed.apk else "an APK the benchmark needs"
    fixes = hints(missed.reason)
    said = (f"gradle finished, but {what} did not install on the phone, so the benchmark did not run "
            f"and wrote no trace. The phone said: {missed.reason}")
    # The code alone, where the reason has one: the run log keeps 800
    # characters of the gist, and the fix comes after it.
    code = _INSTALL_CODE.match(missed.reason)
    short = (code.group(0) if code else missed.reason if len(missed.reason) <= 120
             else missed.reason[:119] + "…")
    return RunnerError(said + "".join(f"\n→ {fix}" for fix in fixes),
                       gist=" → ".join([f"{what} did not install: {short}", *fixes]))


def _with_log(error: RunnerError, gradle_log: Path | None, since: float) -> RunnerError:
    """A gradle round's error with where everything the task printed is, as
    its last line: the lines the error quotes are what matters of thousands,
    and a reason can be longer than they are. Said only where this round
    wrote the file, since `since`: a task that never started leaves the last
    round's."""
    try:
        if gradle_log is None or not when_mod.since(gradle_log.stat().st_mtime, since):
            return error
    except OSError:
        return error
    try:
        shown = gradle_log.resolve().relative_to(Path.cwd().resolve()).as_posix()
    except (OSError, ValueError):
        shown = str(gradle_log)
    said = RunnerError(f"{error}\neverything gradle printed is in {shown}", gist=error.gist)
    said.printed = getattr(error, "printed", None)
    said.kept = getattr(error, "kept", None)
    said.reached = getattr(error, "reached", None)
    return said


def _gradle_round(package: str, out_dir: Path, section: dict, device: str | None,
                  name: str, log: Callable[[str], None], *, settle: bool, under: int,
                  tell: Callable[..., None], make_room: Callable[[], None],
                  gradle_log: Path | None = None,
                  check_failed: Callable[[list[Path]], str | None] | None = None,
                  wrote: Wrote | None = None) -> list[dict]:
    """`collect` in gradle mode: the macrobenchmark records its repeats, and
    the traces it wrote are collected. Each phase told to the progress file
    goes with when it began (`stage_at`)."""
    import time

    from . import power, stabilize

    told = tell

    def tell(**fields) -> None:
        if fields.get("phase"):
            fields.setdefault("stage_at", time.time())
        told(**fields)

    task = GRADLE_TASK.read(section)
    if not task:
        raise RunnerError("runner.mode: gradle needs runner.gradle_task")
    root = Path(PROJECT_ROOT.read(section))
    timeout = _positive(section, TIMEOUT_S)
    env = None
    if settle and not device:
        # To be held still the device has to be known before gradle
        # picks it, and it is picked the way gradle would: the one adb
        # lists, or the one ANDROID_SERIAL names.
        device = pick_device(os.environ.get("ANDROID_SERIAL"))
    # The phone the round runs on, when adb can tell which (#524): how it
    # is powered before the task, and whether the app is still on it
    # after. The connected test task uninstalls the app it tested when it
    # ends, passed or failed, and the next launch-mode round stopped on
    # an app that was not installed, with nothing said of why.
    phone = _gradle_phone(device)
    args = _listed(section, GRADLE_ARGS)
    # An emulator is refused by the benchmark itself (`ERRORS (not
    # suppressed): EMULATOR`), and a person who had only an emulator learnt
    # that after a whole build. The round runs there instead, said out
    # loud, and every trace of it is kept as recorded on one (#1390).
    emulator = is_emulator(phone)
    suppressed = False
    if emulator:
        args, suppressed = suppress_emulator(args)
    # Every part quoted, so each element of the list reaches gradle as one
    # argument with nothing expanded. Joined with spaces, the shell read
    # `$Startup` in a nested test class's name as a variable and ran the
    # benchmark under another filter, and split `-Dorg.gradle.jvmargs=…`
    # at its space. The line logged is the line run.
    command = _join([str(GRADLE.read(section)), str(task), *args])
    log(f"gradle: {command}")
    log(f"  in {root.resolve()}")
    if emulator:
        log(f"  [!] {phone} is an emulator: "
            + (f"suppressErrors={EMULATOR_ERROR} is passed to the macrobenchmark, so that it runs there. "
               if suppressed else "")
            + "Its timings do not describe a phone: the CPU, GPU and scheduler are the host's.")
        tell(emulator=True, suppressed=EMULATOR_ERROR if suppressed else None)
    if device:
        # The connected test tasks run on every device adb lists unless
        # ANDROID_SERIAL names one. `--device` and runner.device used to
        # stop at the other two modes, and the hint for gradle's own "no
        # device" failure recommended runner.device to a mode that never
        # read it.
        env = {"ANDROID_SERIAL": str(device)}
        log(f"  on {device} (ANDROID_SERIAL)")
    elif os.environ.get("ANDROID_SERIAL"):
        log(f"  on {os.environ['ANDROID_SERIAL']} (ANDROID_SERIAL, from the environment)")
    ignored = [k for k in RECORDING_KNOBS if k in section]
    if ignored:
        # Nothing here builds a trace config: the macrobenchmark wrote
        # these traces and chose what went into them. Said out loud
        # because the knobs look like they apply and do not — on the first
        # real run of this mode, `environment: true` sat in the config
        # while the report came back with the thermal counters missing,
        # and the config was not the reason for either half of that.
        log(f"  [!] the macrobenchmark chose what to record, so "
            f"{', '.join('runner.' + k for k in ignored)} "
            f"{'does' if len(ignored) == 1 else 'do'} not apply here. "
            f"What the traces carry is up to the benchmark's own perfetto "
            f"config; the report says which platform state it found.")
        if "compose_names" in ignored:
            log("      Composable names are the benchmark's to switch on: "
                "-Pandroid.testInstrumentationRunnerArguments.androidx."
                "benchmark.perfettoSdkTracing.enable=true in runner.gradle_args.")
        if "recomposition_tracing" in ignored:
            log("      Recomposition tracing is switched on over adb in launch and "
                "command modes only, and is never for a benchmark's timings.")
    had, began = _gradle_look(phone, package)
    if phone and began is not None:
        power.check(phone, began, under, log)
    since = time.time()
    # What collect keeps beside each trace of this round.
    account = {"runner": "gradle", "scenario": name, **(power.facts(began) if began else {}),
               **({"emulator": emulator} if phone else {})}
    # How far the task is, for the page and `status` while it runs.
    watch = GradleWatch(str(task), phone, tell, wrote=wrote)
    told(root=str(root.absolute()))
    try:
        try:
            if settle:
                # One wait, right after the reading before the set: `max_c`
                # alone is its target (#1300).
                with stabilize.Settled(section, str(device), run=_run, log=log,
                                       notify=tell, rest=False) as settled:
                    tell(stages=list(ROUND_STAGES[0 if settled.target_c is not None else 1:]))
                    if settled.target_c is not None:
                        log("  cooldown: before the task only; the macrobenchmark "
                            "runs its repeats back to back")
                    settled.cool()
                    tell(phase=BUILDING)
                    ran = run_command(command, timeout=timeout, knob="runner.timeout_s",
                                      cwd=root, env=env, keep=gradle_log, watch=watch)
            else:
                tell(stages=list(ROUND_STAGES[1:]), phase=BUILDING)
                ran = run_command(command, timeout=timeout, knob="runner.timeout_s",
                                  cwd=root, env=env, keep=gradle_log, watch=watch)
        except RunnerError as e:
            raise _with_log(gradle_failed(e, root, since, out_dir, name, account, check_failed,
                                          wrote=wrote),
                            gradle_log, since) from None
        spent = ran.seconds
        tell(phase=COLLECTING)
        # A build that failed raised above, and one that wrote nothing
        # copies nothing: either way the previous set stays where it was.
        results = harvest(root, since, out_dir, name, before_copy=make_room, wrote=wrote)
        if not results:
            raise _with_log(nothing_written(root, ran), gradle_log, since)
    except RunnerError:
        _uninstalled(phone, package, had, log, keeps_installed(section))
        raise
    for r in results:
        # The macrobenchmark drove these, and how it reset the app
        # between them is its own: none of it is ours to say. Nor are
        # the device's animation scales, which a run with AGP's
        # `animationsDisabled` turns to 0 for its own length and back.
        # How the phone was powered when the task began is.
        recording.write(r["path"], account)
    log(f"  traces collected: {len(results)} in {spent:.0f}s")
    for r in results:
        log(f"    {r['path'].name}  {r['size'] / 1e6:.1f} MB")
    _uninstalled(phone, package, had, log, keeps_installed(section))
    return results


@dataclass
class Prepared:
    """A round in launch or command mode, checked and its device read once
    before the first repeat (`prepare`).

    The last five fields are what the round learns of the device as it goes:
    the last look at the screen, whether the build on the phone is still to
    be read, the markers it was found to carry, the permissions the app
    holds ungranted, and the activity the last launch ended on.
    """

    package: str
    name: str
    mode: str
    iterations: int
    reset: str
    duration_ms: int
    config: str
    names: bool
    device: str
    activity: str | None
    command: str | None
    planted: Planted | None
    # What the device is set to do with the app's animations and activities,
    # and whether the build is debuggable: kept beside every trace (#612,
    # #616, #925).
    settings: dict
    # The screen and power at the last look (screen.py, power.py, #524).
    last: Screen
    # Command mode: the scenario may install another build, so the one on
    # the phone is read again after the first repeat.
    reread: bool = False
    # The markers the build on the phone was found to carry, kept beside the
    # set: a report that finds none of them in the traces then knows the build
    # was not the reason (#536).
    built: list[str] | None = None
    # The runtime permissions the app holds ungranted, once a permission
    # dialog took a launch (#810); None until then.
    withheld: list[str] | None = None
    # The activity the repeat before ended on (#909).
    ended_before: str | None = None
    # Where the project's manifests are, for the activity an alias stands for.
    root: Path | None = None
    # The activity the one started stands for, when that is an
    # `<activity-alias>`: read the first time a launch ends elsewhere than
    # where it started, "" once read and none was found (#1007).
    target: str | None = None
    # How many launches go unrecorded before the round (`runner.warmup`),
    # and when the app was installed where the round's first launch is the
    # first since, as the phone printed it; None where it is not (#1130).
    # `first_since_maybe` where only echolot is known not to have launched
    # it since, the run log holding no launch of it (#1307).
    warmup: int = 0
    first_since: str | None = None
    first_since_maybe: bool = False
    # Whether the phone's `perfetto` takes `--background-wait`: None until a
    # recording without composable names has started, False on a phone where
    # it refused it (#1403).
    waits: bool | None = None
    # The pid of the tracing session the repeat being recorded started, as
    # `perfetto` printed it when it detached; None where it printed none.
    session: str | None = None

    @property
    def asked(self) -> str | None:
        """The activity started, as a component; None in command mode."""
        return component(self.activity) if self.mode == "launch" else None

    def elsewhere(self, ended: str | None) -> bool:
        """Whether a launch that ended on `ended` ended on another activity
        than the one started: neither on it, nor on the activity it is an
        alias of (#1007)."""
        return bool(ended and self.asked) and ended not in (self.asked, self.target)


def prepare(package: str, section: dict, iterations: int, *, device: str | None,
            name: str, names: bool, under: int, planted: Planted | None,
            log: Callable[[str], None], last_launch: float | None = None,
            log_began: float | None = None) -> Prepared:
    """A round in launch or command mode, checked before anything is touched:
    the mode and what it needs, the numbers, the trace config, the device,
    the app on it and its build, its screen and power."""
    from . import power, screen

    mode = str(MODE.read(section))
    if mode not in ("launch", "command"):
        raise RunnerError(
            f"unknown runner.mode: {mode}. Available: launch, command, gradle.")
    command = COMMAND.read(section)
    if mode == "command" and not command:
        raise RunnerError("runner.mode: command needs runner.command")
    if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
        raise RunnerError(
            f"-n / runner.iterations: {iterations!r} is not a number of "
            f"repeats. One or more, in digits.")
    duration_ms = _positive(section, DURATION_MS)
    reset = reset_policy(section, log)
    warm = warmup(section)
    hz = sampling(section, log)
    config = trace_config(package, duration_ms,
                          _listed(section, ATRACE_CATEGORIES) or DEFAULT_CATEGORIES,
                          _positive(section, BUFFER_KB),
                          environment=bool(ENVIRONMENT.read(section)),
                          sampling_hz=hz, compose_names=names)

    dev = pick_device(device)
    activity = None
    if mode == "launch":
        if not installed(dev, package):
            raise RunnerError(
                f"{package} is not installed on {dev}. Install the build you "
                f"mean to measure, and collect again: `am start` of an app that "
                f"is not there prints an error and exits 0, and every trace "
                f"would hold the device and no app. A gradle-mode round "
                f"uninstalls the app it tested when it ends.")
        named = ACTIVITY.read(section)
        activity = (started(str(named), package) if named
                    else resolve_activity(dev, package, Path(PROJECT_ROOT.read(section))))
        log(f"device {dev}, activity {activity}")
    else:
        log(f"device {dev}, scenario: {command}")
    # Markers reach a trace only through a build, and a set recorded straight
    # after `mark --apply` held none of them (#390). Read before the device
    # is held still, so that the cooldown takes the heat of the reading.
    reread = False
    built: list[str] | None = None
    if planted:
        lacking, why = unbuilt(dev, package, planted)
        if lacking and mode == "launch":
            raise RunnerError(unbuilt_sentence(dev, package, planted, lacking))
        if lacking == []:
            built = sorted(planted.names)
            log(_has_line(planted))
        elif mode == "command":
            reread = True
            if lacking:
                log(f"  [!] the build on the phone {_lacks(planted, lacking)}; the "
                    f"scenario may install another, so it is read again after the "
                    f"first repeat")
        else:
            log(_unread_line(planted, why))
    if hz:
        log(f"  sampling callstacks at {hz} Hz (runner.sampling): the app "
            f"runs slower for it, so compare this set only with another "
            f"sampled at the same rate")
    if mode == "launch" and reset == "none" and iterations > 1:
        # Nothing stops the app between repeats, so from the second one on it
        # is still in front and `am start -W` starts nothing: a set that
        # looks recorded and holds one launch at most (#593).
        log(f"  [!] runner.reset_policy: none in launch mode: nothing stops the app "
            f"between repeats, so only the first of these {iterations} can record a "
            f"launch; the others find it still in front. For {iterations} cold "
            f"starts, use reset_policy: force-stop")
    # A launch behind a dark, locked screen starts nothing that can be
    # measured (screen.py). Read before anything is touched, and again
    # before each repeat: a set that waits to cool can outlast the screen.
    # The same read says how the phone is powered (power.py, #524).
    last = screen.ready(dev, _run, log)
    power.check(dev, last, under, log)
    # What the device is set to do with the app's animations and activities,
    # once a round and before the device is held still: kept beside every
    # trace of the round, for the report and for `compare` (#612, #616).
    # Nothing is said here: a scale of 0 is how UI tests run on purpose, and
    # "Don't keep activities" changes little in a cold start. The report says
    # it where it matters.
    # The same read says whether the build on the phone is debuggable, which
    # the trace does not say (#925).
    device_settings = recording.settings(dev, _run, package)
    first_since, maybe = _first_since(dev, package, mode, warm, last_launch, log_began, log)
    return Prepared(package=package, name=name, mode=mode, iterations=iterations,
                    reset=reset, duration_ms=duration_ms, config=config, names=names,
                    device=dev, activity=activity, command=command, planted=planted,
                    settings=device_settings, last=last, reread=reread, built=built,
                    root=Path(PROJECT_ROOT.read(section)), warmup=warm,
                    first_since=first_since, first_since_maybe=maybe)


def _first_since(device: str, package: str, mode: str, warm: int,
                 last_launch: float | None, log_began: float | None,
                 log: Callable[[str], None]) -> tuple[str | None, bool]:
    """When the app was installed, where the round's first launch is the
    first since, said in the round's header, and whether it only may be;
    None where it is not, or where that cannot be told (#1130).

    Launch mode alone: a command-mode scenario may install the app itself,
    and need not launch it. Held against the last launch the run log knows,
    and where it knows none, against its first line (#1307): a project's
    first `collect`, straight after `adb install -r`, is the round #1130 was
    for, and its outlier went unnamed. An install after the log began was
    launched by nothing in echolot since, and repeat 1 may be the first: a
    person can have opened the app by hand. An empty log, or one that began
    after the install, cannot tell, and nothing is said. With
    `runner.warmup` the header names the launches it makes, and the install
    they come after.
    """
    installed = None
    since = last_launch if last_launch is not None else log_began
    maybe = last_launch is None
    if mode == "launch" and since is not None:
        got = installed_at(device, package)
        if got is not None and got.at > since:
            installed = got
    if warm:
        times = "once" if warm == 1 else f"{warm} times"
        log(f"  runner.warmup: the app is launched {times} before the round, "
            f"and not recorded"
            + (f"; the first {'may be' if maybe else 'is'} the first launch since it "
               f"was installed at {installed.said}" if installed else ""))
        return None, False
    if installed is None:
        return None, False
    log(f"  [!] {first_since_said(installed.said, maybe)}; `runner.warmup: 1` launches it "
        f"once before the round without recording it")
    return installed.said, maybe


@dataclass
class Repeat:
    """One recording of a repeat (`record_one`), its trace still on the phone."""

    round: Prepared
    # Which repeat of the set, from 0, and which recording of it, from 1.
    i: int
    attempt: int
    # What `am start -W` said of the launch; in command mode, what the
    # recording window had to say.
    info: dict
    # The stop before the repeat (see _stop): a pid left after it, and
    # whether the app was running when it came.
    left: str
    was: str | None
    # A pid found at the last look right before the recording, and how many
    # times the app was stopped again for it (#523).
    again: str
    restops: int
    # How long the device cooled for, and the cooldown's account of it.
    waited: float
    cooldown: dict | None
    # The screen and power at the look before the recording, and again after
    # a launch the system measured no start for (#593).
    before: Screen
    after: Screen | None = None
    # When the app was installed, for the round's first launch where it is
    # the first since (#1130).
    first_since: str | None = None
    # The app as the repeat found it before its recording, in a command round
    # with `reset_policy: none`; None in any other round, or where the
    # device did not say (#1133).
    at_start: AtStart | None = None
    # Whether the recording started detached, and the scenario
    # `TRACK_EVENT_START_S` after it, rather than once every data source had
    # started (`start_recording`).
    detached: bool = False


def start_recording(p: Prepared, log: Callable[[str], None]) -> bool:
    """Start the repeat's recording on the phone, and say whether it was
    started detached, its data sources not waited for.

    `--background-wait` returns once every data source has started, and the
    scenario starts in a recording that is whole. A round with composable
    names detaches at once: that wait waits on every process with the
    Perfetto SDK and outlasts the recording (see `TRACK_EVENT_START_S`). So
    does a round on a phone whose `perfetto` has no `--background-wait`,
    Android 11's: the first start that refuses it is said once and made
    again with `--background`, and the round asks no more (#1403).
    """
    detached = p.names or p.waits is False
    p.session = None

    def start(flag: str) -> None:
        p.session = _printed_pid(_run(["adb", "-s", p.device, "shell", "perfetto", "-c", "-", "--txt",
                                       "-o", DEVICE_TRACE, flag], stdin=p.config, timeout=120))

    try:
        start("--background" if detached else "--background-wait")
    except RunnerError as e:
        if detached or not _NO_BACKGROUND_WAIT.search(str(e)):
            raise
        p.waits = False
        log(NO_BACKGROUND_WAIT_LINE)
        start("--background")
        return True
    if not detached:
        p.waits = True
    return detached


def _printed_pid(out: str | None) -> str | None:
    """The pid `perfetto` prints on its last line when it detaches; None
    where it printed none."""
    lines = (out or "").strip().splitlines()
    return lines[-1].strip() if lines and lines[-1].strip().isdigit() else None


# The `perfetto` that writes echolot's recording, by its command line, for a
# session whose pid is not known. The brackets keep the pattern from matching
# the command line of the shell that runs `pkill` or `pgrep` with it.
RECORDING_MATCH = "'[p]erfetto.*echolot[.]pftrace'"
# SIGTERM to it; no such process is no failure.
PKILL_RECORDING = f"pkill -TERM -f {RECORDING_MATCH}; [ $? -le 1 ]"
# How long a session sent SIGTERM is given to write its file and end.
STOP_WAIT_S = 10


def _ended(pid: str | None) -> str:
    """A command for the phone that waits up to `STOP_WAIT_S` for the
    session `pid`, or any recording of echolot's where it is None, to end,
    and fails where it has not."""
    alive = f"kill -0 {pid} 2>/dev/null" if pid else f"pgrep -f {RECORDING_MATCH} >/dev/null"
    return (f"i=0; while {alive}; do i=$((i+1)); "
            f"[ $i -gt {STOP_WAIT_S * 2} ] && exit 1; sleep 0.5; done; true")


def stop_recording(p: Prepared) -> str | None:
    """The session `start_recording` began, ended with SIGTERM, on which
    perfetto writes its file and exits, and the file removed. The session is
    found by the pid perfetto printed, and by its output path where it
    printed none or that pid is gone. Returned: None where it ended, or the
    words that say it may not have."""
    dev = p.device
    up = f"may run on until its {p.duration_ms / 1000:g} s are up"
    why = None
    for ask in ([["kill", "-TERM", p.session]] if p.session else []) + [[PKILL_RECORDING]]:
        try:
            _run(["adb", "-s", dev, "shell", *ask], timeout=10)
            why = None
            break
        except RunnerError as e:
            # adb's own last line: the command is the one above.
            why = str(e).strip().splitlines()[-1]
    said = None
    if why is not None:
        said = f"the recording on the phone could not be stopped ({why}) and {up}"
    else:
        try:
            _run(["adb", "-s", dev, "shell", _ended(p.session)], timeout=STOP_WAIT_S + 30)
        except RunnerError:
            said = (f"the recording on the phone was still running {STOP_WAIT_S} s after it "
                    f"was stopped, and {up}")
    p.session = None
    # The file goes whether the session ended or not. perfetto opened it
    # when it started, and a session that runs on writes on under no name,
    # which no list of what the round left can show at a size it has not
    # reached yet.
    with contextlib.suppress(RunnerError):
        _run(["adb", "-s", dev, "shell", "rm", "-f", DEVICE_TRACE])
    return said


@contextlib.contextmanager
def _recording(p: Prepared, log: Callable[[str], None], stages: Stages | None):
    """The block in which the phone records the repeat: a stop or an error
    in it ends the recording (`stop_recording`) before it goes on. Where the
    recording may not have ended, a stop tells the progress file
    (`recording_left`), for the line `collect` ends with; an error says so
    in the log."""
    try:
        yield
    except BaseException as e:
        said = stop_recording(p)
        if said is not None:
            if isinstance(e, KeyboardInterrupt) and stages is not None:
                stages.tell(recording_left=said)
            else:
                log(f"  [!] {said}")
        raise


# Said once, before the first repeat's line, on a phone whose `perfetto`
# refused `--background-wait`.
NO_BACKGROUND_WAIT_LINE = (
    f"  [!] this phone's perfetto has no --background-wait, which came in Android 12: "
    f"each recording starts detached, and the scenario {TRACK_EVENT_START_S} s after it")


def _unmeasured(mode: str, reset: str, info: dict) -> bool:
    """After a force-stop `UNKNOWN` is a launch the system measured no start
    for. Without a stop, `UNKNOWN` or a `TotalTime: 0` is the app still in
    front from the repeat before: the trace holds no launch (#593)."""
    return (mode == "launch"
            and (str(info.get("launch_state", "")).startswith("UNKNOWN")
                 or (reset == "none" and info.get("total_time_ms") == 0)))


def warm_up(p: Prepared, k: int, log: Callable[[str], None]) -> None:
    """Launch `k` of `runner.warmup`'s, before the round: the app stopped and
    launched, or the scenario's command run, with nothing recording (#1130).
    In launch mode the app is stopped after the last, so that repeat 1
    starts it whatever `reset_policy` says."""
    dev = p.device
    if p.reset == "force-stop" or p.mode == "launch":
        _stop(dev, p.package)
    head = f"  [warm-up {k + 1}/{p.warmup}]"
    if p.mode == "launch":
        info = _launch(dev, p.activity)
        if info.get("launch_error"):
            said = f"am start: {info['launch_error']}"
        elif info.get("total_time_ms") is not None:
            said = (f"am start -W: {info['total_time_ms']} ms"
                    + (f" ({info['launch_state']})" if info.get("launch_state") else ""))
        else:
            said = "launched"
        log(f"{head} {said}, not recorded")
        if k + 1 == p.warmup and p.reset != "force-stop":
            _stop(dev, p.package)
    else:
        run_command(p.command, timeout=p.duration_ms // 1000 + 300,
                    knob="runner.duration_ms", env={"ANDROID_SERIAL": dev})
        log(f"{head} the scenario ran, not recorded")


def record_one(p: Prepared, settled, i: int, attempt: int,
               log: Callable[[str], None], stages: Stages | None = None) -> Repeat:
    """Repeat `i` of the round, recorded once: the app stopped, the device
    cooled, the screen looked at, the trace recorded around the launch or
    the scenario's command. The trace stays on the phone; what the launch
    ran into is read while the phone is as it left it. `stages` is told
    each stage as it begins, up to the trace's pull (`SAVE`). A stop or an
    error while the phone records ends the recording (`_recording`)."""
    import time

    from . import launch as launch_mod
    from . import power, screen

    enter = stages.enter if stages is not None else (lambda name, **also: None)
    dev, package, iterations, duration_ms = p.device, p.package, p.iterations, p.duration_ms
    if p.reset == "force-stop":
        enter(STOP)
    # HOME, the force-stop and a wait for the process to be gone (see
    # _stop), before the device cools and not after (#611). Cooled
    # with the app in front, a job it scheduled during the wait was
    # due by the force-stop, and the system started the process for
    # it 95–112 ms after the kill: on an A51, 47 of 59 repeats that
    # had waited began warm, and 0 of 51 that had not. Stopped first,
    # nothing of the app runs while the device cools.
    left, was = _stop(dev, package) if p.reset == "force-stop" else ("", None)
    if settled.cooldown is not None:
        enter(COOL)
    waited = settled.cool()
    enter(TRACE)
    # `max_c` is the temperature this repeat waited for: the config's, or the
    # phone's own reading before the set + 2 °C when that is higher (#1300).
    cooldown = None if settled.cooldown is None else {
        "max_c": settled.target_c, "sensor": settled.sensor,
        "before_c": (round(settled.last_c, 1) if settled.last_c is not None else None)}
    during = f"before repeat {i + 1} of {iterations}"
    now = screen.ready(dev, _run, log, during=during)
    power.between(dev, p.last, now, during, log)
    p.last = now
    # A last look right before the recording: whatever started the
    # app during the wait, it is stopped again, and the repeat says
    # so. A process back after that stop is stopped once more
    # (RESTOPS): a recording made with it there is known not to be
    # cold before it begins (#523). What is left after that is said
    # under the repeat's line.
    again = _running(dev, package) if p.reset == "force-stop" else ""
    restops = 0
    while again and restops < RESTOPS and (restops == 0 or left):
        left, _ = _stop(dev, package)
        restops += 1
    # A command round that stops nothing records the app as the run before
    # left it: read before the recording, said before the first, and kept
    # with every repeat for `analyze` to name one that started apart (#1133).
    found = (at_start(dev, package) if p.mode == "command" and p.reset == "none"
             else None)
    if found is not None and i == 0 and attempt == 1:
        log(f"  {found.said}")
    _run(["adb", "-s", dev, "shell", "rm", "-f", DEVICE_TRACE])
    with _recording(p, log, stages):
        detached = start_recording(p, log)
        recording_since = time.monotonic()
        # The trace's own window began: perfetto ends it `duration_ms` on.
        enter(OPEN if p.mode == "launch" else RUN, traced_at=time.time(), trace_s=duration_ms / 1000)
        if detached:
            time.sleep(TRACK_EVENT_START_S)

        info: dict = {}
        if p.mode == "launch":
            began = time.monotonic()
            info = _launch(dev, p.activity)
            # The recording runs `duration_ms` from its start, and the
            # intent is sent some way into it: a launch that took the
            # rest ends after the trace does (#921).
            info["recorded_after_ms"] = round(duration_ms - (began - recording_since) * 1000)
        else:
            spent = run_command(p.command, timeout=duration_ms // 1000 + 300,
                                knob="runner.duration_ms",
                                env={"ANDROID_SERIAL": dev}).seconds
            if spent * 1000 > duration_ms:
                log(f"  [!] the scenario ran {spent:.0f}s against a "
                    f"{duration_ms / 1000:.0f}s recording window — the trace "
                    f"covers only its beginning")

        enter(RECORD)
        _run(["adb", "-s", dev, "shell",
              "while pidof perfetto > /dev/null; do sleep 0.5; done"],
             timeout=duration_ms // 1000 + 300)
    enter(SAVE)
    # Command mode: whatever the scenario installed is on the phone
    # now, and it is what this repeat recorded. Stopped before the
    # trace takes a name, as a launch that failed is.
    if p.reread and p.planted:
        p.reread = False
        lacking, why = unbuilt(dev, package, p.planted)
        if lacking:
            _run(["adb", "-s", dev, "shell", "rm", "-f", DEVICE_TRACE])
            raise RunnerError(f"repeat 1 of {iterations}: "
                              + unbuilt_sentence(dev, package, p.planted, lacking))
        if lacking == []:
            p.built = sorted(p.planted.names)
        log(_has_line(p.planted) if lacking == [] else _unread_line(p.planted, why))
    repeat = Repeat(round=p, i=i, attempt=attempt, info=info, left=left, was=was,
                    again=again, restops=restops, waited=waited, cooldown=cooldown,
                    before=now, at_start=found, detached=detached)
    # A launch that `am start` refused is judged on what it said (#385), and
    # nothing more is read for it.
    if info.get("launch_error"):
        return repeat
    # A launch the system measured no start for, after a stop: a screen that
    # went dark or locked since the look before explains it (see judge).
    if _unmeasured(p.mode, p.reset, info) and p.reset == "force-stop":
        repeat.after = screen.read(dev, _run)
        if repeat.after.dark or repeat.after.locked:
            return repeat
    # The system's permission dialog is no activity the app went on
    # to: it came up over the app before its first frame and took the
    # launch (#810). What the app holds ungranted is read the first
    # time, for the command that grants it, and kept with every
    # repeat the dialog took.
    if p.mode == "launch" and launch_mod.permission_dialog(info.get("activity")):
        if p.withheld is None:
            p.withheld = ungranted(dev, package)
        info["ungranted"] = p.withheld
    # A launcher that is an `<activity-alias>` ends its launch on the
    # activity it stands for, and `am start -W` names that one: the same
    # activity, read once, after the recording, so that the question asked
    # of the device is not in the trace (#1007).
    elif p.mode == "launch" and p.target is None and p.elsewhere(info.get("activity")):
        p.target = alias_target(dev, p.asked, p.root) or ""
    return repeat


@dataclass
class Verdict:
    """Whether a repeat counts (`judge`), and the reason when it does not."""

    # "keep": one of the set's. "aside": stopped, and not a cold start all
    # the same; kept under a name of its own and recorded again (#523).
    # "stop": the round stops here, for `reason`.
    outcome: str
    # Why the repeat does not count: the sentence the round stops with, or
    # the line said under a repeat set aside. None for one kept.
    reason: str | None
    # How `am start -W` said the launch started, "" where it said nothing.
    state: str
    # True: stopped, and `am start -W` said COLD. False: stopped, and it was
    # not. None: nothing to judge by.
    cold: bool | None
    # With nothing stopping the app, `am start -W` measured no start, and
    # the trace holds no launch (#593).
    no_launch: bool
    # What is said under the repeat's line, and kept beside its trace with
    # the rest of how it started (#619).
    notes: list[str]
    # The line the first look at the set's first trace adds, when it has
    # one (#536).
    said: str | None = None


# Said under a repeat whose launch `am start -W` measured no start for after
# a stop, the screen on and unlocked (#593), unless its trace says why
# (`crashed_line`).
MAY_HOLD_NONE = ("[!] am start -W measured no start, with the screen on and unlocked: "
                 "this trace may hold none")


def crashed_line(said: str) -> str:
    """What is said under a repeat whose launch measured no start, in place
    of `MAY_HOLD_NONE`, when its trace holds the app's crash while it
    started (#1159): `said` is the crash, and `analyze` leaves the trace out
    of the set."""
    return (f"[!] am start -W measured no start, and {said} analyze leaves this "
            f"trace out of the set")


def judge(repeat: Repeat, look: tuple[str | None, str | None] | None = None) -> Verdict:
    """Whether `repeat` counts, and why not: a launch that started nothing,
    one behind a screen that went dark, one that was not cold after the
    stop. Reads nothing from the phone: `record_one` read what is needed.

    `look` is what `check_first` said of the set's first trace, once it is
    pulled: `(stop, note)`. A scenario that never reached its screen, or
    whose app drew no frame, stops the round there (#536, #849); in a round
    of one repeat the trace is kept, to look at.
    """
    from . import screen

    p, info = repeat.round, repeat.info
    where = f"repeat {repeat.i + 1} of {p.iterations}"
    state = str(info.get("launch_state", ""))
    unmeasured = _unmeasured(p.mode, p.reset, info)

    def stop(reason: str) -> Verdict:
        return Verdict("stop", reason, state, None, False, [])

    # `am start` refused, an activity that is not there most often,
    # and exited 0 all the same: the repeat recorded the device and
    # no app. Stopped before the trace takes a name (#385).
    if info.get("launch_error"):
        return stop(f"{where}: `am start -W -n {p.activity}` "
                    f"started nothing: {info['launch_error']} Check "
                    f"runner.activity, and that the build installed is the one "
                    f"it names.")
    # After a force-stop `UNKNOWN` is a launch the system measured no
    # start for. A screen that went dark or locked since the check
    # explains it, and the set stops before the trace takes a name;
    # on a screen that is on and unlocked the line says so (#593).
    after = repeat.after
    if unmeasured and p.reset == "force-stop" and after is not None \
            and (after.dark or after.locked):
        return stop(screen.unmeasured_sentence(p.device, after, where))
    # Stopped, and the process was running again by the start all the
    # same (#404): `am start -W` says so for a launch, and the pid left
    # after the stop says it where `am start` says nothing.
    restarted = (p.reset == "force-stop" and not unmeasured
                 and (state in NOT_COLD or (bool(repeat.left) and state != "COLD")))
    no_launch = unmeasured and p.reset == "none"
    notes: list[str] = []
    if repeat.again:
        notes.append(_stopped_again_line(p.package, repeat.again, repeat.waited,
                                         repeat.restops))
    if no_launch:
        notes.append("[!] am start -W measured no start: the app was still in "
                     "front, and with reset_policy: none nothing stopped it, so "
                     "this trace holds no launch")
    elif unmeasured:
        notes.append(MAY_HOLD_NONE)
    not_cold = _not_cold_line(p.package, repeat.left) if restarted else None
    if not_cold:
        notes.append("[!] " + not_cold)
    outlasted = _outlasted_line(info, p.duration_ms)
    if outlasted:
        notes.append(outlasted)
    # Where the launch ended, against where it was started (#909).
    # Said when it ended elsewhere, unless the repeat before ended
    # there too: a splash that hands over to the app's main activity
    # does that in every repeat, and one line says it. An alias ends on
    # the activity it stands for, which is no other (#1007).
    ended, asked = info.get("activity"), p.asked
    if p.elsewhere(ended) and ended != p.ended_before:
        notes.append(_dialog_line(ended, p.package, info["ungranted"])
                     if "ungranted" in info else _elsewhere_line(ended, asked))
    cold = (False if restarted else True
            if p.mode == "launch" and p.reset == "force-stop" and state == "COLD"
            else None)
    verdict = Verdict("aside" if restarted else "keep", not_cold, state, cold,
                      no_launch, notes)
    if look is None or restarted:
        return verdict
    halt, note = look
    if halt and p.iterations == 1:
        # The one trace there is: kept, to look at.
        note = (f"{halt}: the scenario did not get where it was going. "
                f"Look at the phone before recording more")
    elif halt:
        return stop(f"{where}: {halt}. The scenario did not "
                    f"get where it was going, and nothing more was recorded. Look "
                    f"at the phone: an error screen, no network, a dialog in the "
                    f"way. Once it shows the scenario's screen, collect again.")
    if note:
        verdict.said = note
        verdict.notes.append(f"[!] {note}")
    return verdict


def repeat_facts(repeat: Repeat, verdict: Verdict) -> dict:
    """How the repeat was recorded and how it started, kept beside its
    trace (`recording.write`, #619)."""
    from . import power

    p, info = repeat.round, repeat.info
    return {
        "runner": p.mode, "reset_policy": p.reset, "app_at_stop": repeat.was,
        "app_at_start": repeat.at_start.state if repeat.at_start else None,
        "warmup": p.warmup,
        "scenario": p.name,
        # Whether the phone was an emulator, for the report to say and
        # `compare` to refuse against a phone (#1390).
        "emulator": is_emulator(p.device),
        # How the recording started: once every data source had (`waited`),
        # or detached, the scenario `scenario_after_s` after it (#1403).
        "recording_start": ({"waited": False, "scenario_after_s": TRACK_EVENT_START_S}
                            if repeat.detached else {"waited": True}),
        **p.settings,
        "cooldown": repeat.cooldown,
        **({"markers_in_build": p.built} if p.built is not None else {}),
        # The screen read after a launch that measured no start, when there
        # was one, and the look before the recording otherwise.
        **power.facts(repeat.after if repeat.after is not None else repeat.before),
        "launch": {
            "repeat": repeat.i + 1, "attempt": repeat.attempt,
            "state": verdict.state or None,
            "total_time_ms": info.get("total_time_ms"),
            "cold": verdict.cold,
            # The activity the launch ended on, as `am start -W`
            # said, and the one it started; None in command mode
            # (#909).
            "activity": info.get("activity"),
            "asked": p.asked,
            # The activity `asked` stands for, when it is an alias (#1007).
            **({"target": p.target} if p.target else {}),
            # The runtime permissions the app held ungranted, read
            # when the launch ended on the permission dialog (#810).
            **({"ungranted": info["ungranted"]} if "ungranted" in info else {}),
            # The first launch since the app was installed, at the time
            # the phone printed (#1130): `analyze` names it.
            **({"first_since_install": repeat.first_since} if repeat.first_since else {}),
            # The activity in front before the recording, where the app as
            # the repeat found it had one resumed (#1133).
            **({"resumed_at_start": repeat.at_start.activity}
               if repeat.at_start and repeat.at_start.activity else {}),
            "notes": verdict.notes,
            # With nothing stopping the app, `am start -W` measured
            # no start, and the trace holds no launch (#593): the
            # next step's line leaves it out (#856).
            **({"no_launch": True} if verdict.no_launch else {}),
        }}


def keep_or_set_aside(repeat: Repeat, verdict: Verdict, out: Path, first: Path | None,
                      make_room: Callable[[], None], log: Callable[[str], None],
                      look: Callable[[Path], str | None] | None = None,
                      wrote: Wrote | None = None,
                      take: Callable[[Path], int] | None = None) -> dict:
    """The repeat's trace pulled from the phone under the set's next name,
    `out`, or beside the set when `verdict` sets it aside (#523), with how it
    started beside it. `first` is the folder the set's first trace waits in
    for its look (#857); the set before makes room for any other trace.
    `look` reads a kept trace whose launch measured no start, once pulled
    and before its lines are said, for what it holds in place of
    `MAY_HOLD_NONE` (#1159). `take` appends to the pulled trace what the app
    traced itself, Tracing 2.0's composable names (#1385).

    Returned: the recording as `collect` returns it, and the line said."""
    p, info = repeat.round, repeat.info
    if verdict.no_launch:
        info["no_launch"] = True
    if verdict.outcome == "aside":
        info["not_cold"] = True
    # Any other trace is recorded and about to take its name: the
    # moment the previous set has to make room, and not a moment
    # earlier. A recording set aside is the round's own, and left
    # beside the set before it would be taken for one of that set's.
    if first is None:
        make_room()
    if verdict.outcome == "aside":
        # Out of the set, under a name no glob of its repeats takes,
        # and kept: it is what the system did to the app (#523).
        info["aside"] = True
        out = _aside_path(out, verdict.state)
    pulled = first / out.name if first is not None else out
    if wrote is not None:
        wrote.file(pulled)
    info.update(_pull(p.device, pulled))
    # While the app is still up, and before anything reads the trace.
    if take is not None:
        info["size"] += take(pulled)
    left = _clear_device_trace(p.device)
    info["repeat"], info["asked"] = repeat.i + 1, p.asked
    if repeat.first_since:
        info["first_since_install"] = repeat.first_since
        if p.first_since_maybe:
            info["first_since_maybe"] = True
    if p.target:
        info["target"] = p.target
    info["device"] = p.device
    if look is not None and MAY_HOLD_NONE in verdict.notes:
        said = look(pulled)
        if said:
            verdict.notes[verdict.notes.index(MAY_HOLD_NONE)] = crashed_line(said)
    recording.write(pulled, repeat_facts(repeat, verdict))

    extra = ""
    if info.get("total_time_ms") is not None:
        extra = f", am start -W: {info['total_time_ms']} ms"
    if info.get("launch_state"):
        extra += f" ({info['launch_state']})"
    log(f"  [{repeat.i + 1}/{p.iterations}] {out.name}  "
        f"{info['size'] / 1e6:.1f} MB{extra}")
    for note in verdict.notes:
        log("      " + note)
    if left:
        log("      " + left)
    return info


# How long the app's process may take to be gone after `am force-stop`, in
# polls of 0.1 s: 5 s, as long as the Macrobenchmark library waits for it.
STOP_POLLS = 50
# And how long it has to stay gone, in seconds. On an A51 the system had it
# running again 65–95 ms after the kill, a moment after it was first gone.
STOP_SETTLE_S = 0.5
# How many times the app is stopped again when the last look before a
# recording finds it running: once, and once more if that stop leaves it
# there. A recording begun with the process up is known not to be cold
# before it starts (#523).
RESTOPS = 2

# What `am start -W` calls a launch that found the process running.
NOT_COLD = ("WARM", "HOT", "RELAUNCH")


# The first line the stop's shell prints: whether the app was running when
# the stop came, before HOME and the kill.
_BEFORE = re.compile(r"^was:(running|stopped)\s*$", re.MULTILINE)


def _stop(device: str, package: str) -> tuple[str, str | None]:
    """Stops the app before a cold start: the pids of it still running after,
    if any, and whether it was running when the stop came.

    HOME first. With an activity of the app on screen, `am force-stop` was
    followed at once by the system starting the process again for that
    activity: `am_proc_start … top-activity` in the events log, 65–95 ms
    after the kill on an A51 (Android 13), before the recording began. `am
    start -W` then said WARM, and the trace held neither the process start
    nor `bindApplication` — from the second repeat on, since the repeat
    before had left the app in front (#404). An app with one process stays
    dead; one whose activity is bound to a service in a second process of
    its own came back 8 times of 8. With the app in the background there is
    no activity of it on screen to start it for: 0 of 8.

    Then the process has to be gone, which takes the kernel a moment after
    the kill, and stay gone for STOP_SETTLE_S: the old process was gone at
    the first look, and the new one was there a moment later. The wait is
    bounded, and a pid there at its end is the answer: the process is
    running again. One `adb shell` call, so that nothing of the host's comes
    in between.

    Whether it was running is `running` or `stopped`, or None when the
    answer did not say, and it goes into the account `collect` keeps beside
    the trace (recording.py). A repeat whose stop found the app running
    begins soon after a kill, unless the device has to cool in between, and
    shares the device with the system cleaning up after the process it
    killed: the same APK recorded that way, and recorded after a stop made
    earlier, came out 0.68 s apart in the window with every start cold and
    nothing else to tell the two apart (#533).
    """
    import shlex

    app = shlex.quote(package)
    out = _run(["adb", "-s", device, "shell",
                f"if pidof {app} > /dev/null; then echo was:running; else echo was:stopped; fi; "
                f"input keyevent KEYCODE_HOME; am force-stop {app}; i=0; "
                f"while pidof {app} > /dev/null && [ $i -lt {STOP_POLLS} ]; do "
                f"sleep 0.1; i=$((i + 1)); done; sleep {STOP_SETTLE_S}; "
                f"pidof {app} || true"],
               timeout=60)
    was = _BEFORE.search(out)
    return " ".join(_BEFORE.sub("", out).split()), was.group(1) if was else None


def _running(device: str, package: str) -> str:
    """The pids of the app's process, if it has one; empty when it has none."""
    import shlex

    app = shlex.quote(package)
    pids = _run(["adb", "-s", device, "shell", f"pidof {app} || true"], timeout=60)
    return " ".join(pids.split())


# An activity line of `dumpsys activity activities`: `mResumedActivity:` up to
# Android 11, `topResumedActivity=` and `ResumedActivity:` from 12 on, each an
# `ActivityRecord{<hash> u<user> <component> t<task>}`.
_RESUMED = re.compile(r"ResumedActivity[:=]\s*ActivityRecord\{\S+\s+u\d+\s+(\S+/\S+)")
_PID = re.compile(r"^pid:(.*)$", re.MULTILINE)


@dataclass(frozen=True)
class AtStart:
    """The app as a repeat found it before its recording began (#1133).

    `state` is `stopped` (no process), `running` (a process, none of its
    activities resumed) or `resumed`, with `activity` the component of the
    one in front."""

    state: str
    activity: str | None = None

    @property
    def said(self) -> str:
        """How the round's header says it."""
        if self.state == "stopped":
            return "the app is not running: the first run starts it cold"
        if self.state == "resumed":
            return f"the app is running, on `{short_activity(self.activity)}`"
        return "the app is running, with none of its activities in front"


def short_activity(name: str | None) -> str:
    """`MainActivity` of `com.example.app/.MainActivity`: the class alone."""
    cls = activity_class(component(name)) or str(name or "")
    return cls.rsplit(".", 1)[-1]


def at_start(device: str, package: str) -> AtStart | None:
    """Whether the app's process is running before a repeat, and whether
    one of its activities is resumed: one `adb shell` call, before the
    recording begins, so that nothing of it is in the trace. None when the
    device did not answer.

    A command round with `reset_policy: none` records the app as the run
    before left it, and a scenario whose first step is `am start` on the
    running app measures a cold start when there is none to find: after an
    install, or after another scenario stopped it. In a field run the app was
    opened by hand before every check of such a journey, and nothing
    `collect` said told that it mattered.
    """
    import shlex

    app = shlex.quote(package)
    out = _run(["adb", "-s", device, "shell",
                f'echo "pid:$(pidof {app})"; '
                f"dumpsys activity activities | grep -e ResumedActivity; true"],
               timeout=60)
    pid = _PID.search(out)
    if pid is None:
        return None
    if not pid.group(1).strip():
        return AtStart("stopped")
    mine = [c for c in _RESUMED.findall(out) if c.split("/", 1)[0] == package]
    return AtStart("resumed", component(mine[0])) if mine else AtStart("running")


def _stopped_again_line(package: str, pids: str, waited: float, stops: int = 1) -> str:
    """The line under a repeat whose app was running again by its recording
    (#611), and how many times it was stopped for it (#523)."""
    after = f"after the {waited:.0f}s cooling wait" if waited else "after the stop"
    times = "again" if stops == 1 else "again, twice,"
    return (f"{package} was running again {after} (pid {pids}), and was stopped "
            f"{times} before the recording")


def _elsewhere_line(ended: str, asked: str) -> str:
    """The line under a repeat whose launch ended on another activity than the
    one started (#909)."""
    return (f"the launch ended on {activity_class(ended)}, not on the "
            f"{activity_class(asked)} it started: the app went on to another "
            f"activity by itself")


def _dialog_line(ended: str, package: str, withheld: list[str] | None,
                 every: str = "the launch") -> str:
    """What is said of launches the system's permission dialog took (#810):
    under the first repeat it took, and at the end of the set."""
    from . import launch as launch_mod
    dialog = ended.split("/", 1)[0]
    cls = (activity_class(ended) or "").rsplit(".", 1)[-1]
    each = "it" if every == "the launch" else "each"
    return (f"[!] a permission dialog took {every}: {each} ended on {dialog}'s {cls}, "
            f"which came up over {package} before its first frame. Every launch "
            f"ends there until the permission is granted, and `window: launch` "
            f"finds no launch of the app in such a trace: "
            f"{launch_mod.grant_said(package, withheld)}")


# `dumpsys package <pkg>`: each user's runtime permissions under a header of
# their own, one a line, `name: granted=false, flags=[ … ]`.
_RUNTIME = "runtime permissions:"
_WITHHELD = re.compile(r"^\s*([\w.]+): granted=false\b")


def proc_starts(device: str | None) -> str:
    """The command that lists what the system started processes for, on the
    phone the round recorded on: `adb` without `-s` fails with "more than one
    device" on a machine with two attached, and runs on the wrong one when
    the other is the only one left (#915)."""
    serial = f" -s {device}" if device else ""
    return f"adb{serial} logcat -b events -d | grep am_proc_start"


def _outlasted_line(info: dict, duration_ms: int) -> str | None:
    """The line under a repeat whose launch took longer than the recording
    had left after the intent (#921), or None.

    A debug build of a large app cold-starts in about 11 s against the 12 s
    default: `am start -W` said 11,195 ms and nothing else was said, and
    `analyze` then refused the whole set as holding no launch.
    """
    took, left = info.get("total_time_ms"), info.get("recorded_after_ms")
    if not isinstance(took, int) or not isinstance(left, int) or took < left:
        return None
    return (f"[!] am start -W took {took:,} ms, and the recording held only "
            f"{max(left, 0) / 1000:.1f} s after the intent: the trace ends before the "
            f"launch's first frame, and `analyze` leaves it out. Raise "
            f"`runner.duration_ms` (now {duration_ms:,})")


def ungranted(device: str, package: str) -> list[str]:
    """The runtime permissions `package` holds without a grant, as
    `dumpsys package` lists them; empty when the device does not say.

    Read when a launch ended on the permission dialog (#810): the dialog
    asks for one of these, and `pm grant` of it before recording is what
    gives the app its own launch back.
    """
    try:
        out = _run(["adb", "-s", device, "shell", "dumpsys", "package", package],
                   timeout=30)
    except Exception:  # a sentence's worth of help is not worth the repeat
        return []
    return parse_ungranted(out)


def parse_ungranted(out: str) -> list[str]:
    """The names under `runtime permissions:` with `granted=false`, once
    each, in the order listed."""
    names: list[str] = []
    inside = False
    for line in out.splitlines():
        text = line.strip()
        if text.endswith(":"):  # the next section's header
            inside = text == _RUNTIME
            continue
        m = _WITHHELD.match(line)
        if inside and m and m.group(1) not in names:
            names.append(m.group(1))
    return names


def activities_said(results: list[dict],
                    anchors: tuple[str | None, str] | None = None) -> str | None:
    """What `collect` says at the end of a launch set whose repeats did not all
    end on the activity started (#909), or None.

    `anchors` are the scenario's start and end, for a window cut by them: such
    a window does not run until the activity the app went on to drew, as
    `window: launch` does, but to the first end after the start, which may be
    the frame of the activity started (#1441).

    Repeats that ended on different activities measured two journeys: an app
    that opens the page read last, a login or an onboarding by itself does
    that now and then, and the launch's window runs on through the second
    activity. Wikipedia's did it in 2 of 13 cold starts, 497 and 572 ms against
    273–317, and each was recorded as an ordinary `COLD`. Which repeat is the
    odd one out is the set's to say and not the activity started's: a splash
    that hands over to the main activity ends every launch elsewhere, and that
    is the app's start. So the set is counted, and `analyze` leaves out the
    activity fewer repeats ended on.
    """
    from collections import Counter

    from . import launch as launch_mod
    ended = [(r.get("repeat"), r.get("activity")) for r in results if r.get("activity")]
    if not ended:
        return None
    counts = Counter(a for _, a in ended)
    asked = next((r.get("asked") for r in results if r.get("asked")), None)
    # An alias and the activity it stands for are one activity (#1007).
    target = next((r.get("target") for r in results if r.get("target")), None)
    if target and asked:
        counts = Counter(asked if a == target else a for a in counts.elements())
        ended = [(r, asked if a == target else a) for r, a in ended]
    if len(counts) == 1:
        (only, n), = counts.items()
        if not asked or only == asked:
            return None
        every = "the launch" if n == 1 else f"every launch of the {n}"
        if launch_mod.permission_dialog(only):
            # The dialog's line, whose `[!]` the caller puts in front itself.
            withheld = next((r["ungranted"] for r in results if r.get("ungranted")), None)
            return _dialog_line(only, asked.split("/", 1)[0], withheld,
                                every=every).removeprefix("[!] ")
        if anchors is None:
            return (f"{every} ended on {activity_class(only)}, not on the "
                    f"{activity_class(asked)} it started: the app went on to it by "
                    f"itself, and the window runs until it drew. A splash that hands "
                    f"over does that; a login or an onboarding screen is not the start "
                    f"you meant to measure")
        start, end = anchors
        after = f" after `{start}`" if start else ""
        return (f"{every} ended on {activity_class(only)}, not on the "
                f"{activity_class(asked)} it started: the app went on to it by "
                f"itself. A splash that hands over does that; a login or an "
                f"onboarding screen is not the start you meant to measure. The "
                f"window ends at the first `{end}`{after}, which may be "
                f"{activity_class(asked)}'s, not {activity_class(only)}'s: analyze "
                f"says when it is")
    # The most repeats' first, the one started where as many ended elsewhere.
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0] != asked))
    (most, n_most), rest = ranked[0], ranked[1:]
    parts = []
    for name, _ in rest:
        repeats = [str(r) for r, a in ended if a == name and r is not None]
        which = (f"repeat {repeats[0]}" if len(repeats) == 1
                 else f"repeats {', '.join(repeats[:-1])} and {repeats[-1]}")
        parts.append(f"{activity_class(name)} in {which}")
    led = n_most > rest[0][1] or most == asked
    then = ("analyze reads the activity most repeats ended on, and leaves out and "
            "names the others" if led else
            "as many ended on each, so analyze reads them all and says the medians "
            "mix two journeys")
    dialog = next((name for name in counts if launch_mod.permission_dialog(name)), None)
    # A dialog answered in the middle of the set is the usual way to get here.
    why = (f"{activity_class(dialog)} is the system's permission dialog, which came "
           f"up over the app before its first frame and took those launches until "
           f"the permission was granted" if dialog else
           "the app went on to another screen by itself (a page read last, a login, "
           "an onboarding)")
    return (f"the launches did not end on one activity: {'; '.join(parts)}, "
            f"{activity_class(most)} in the other {n_most}. A launch that ended on "
            f"another activity measured another journey: {why}. {then}")


def _aside_path(out: Path, state: str) -> Path:
    """Where a recording that did not start cold is kept: beside the set, as
    `<name>_iterNNN-warm.perfetto-trace` (`-hot`, `-relaunch`, `-not-cold`
    where `am start` gave no state), a name `_ITERATION` does not match, so
    that `status`, `next` and `collect`'s own list leave it out. It goes with
    its set when the set is set aside (#523)."""
    stem = out.name.removesuffix(".perfetto-trace")
    word = state.lower() if state in NOT_COLD else "not-cold"
    path, n = out.with_name(f"{stem}-{word}.perfetto-trace"), 1
    while path.exists():
        n += 1
        path = out.with_name(f"{stem}-{word}-{n}.perfetto-trace")
    return path


def _not_cold_line(package: str, left: str) -> str:
    """The line under a repeat that was stopped and did not start cold (#404)."""
    when = (f"{package} was running again before the recording began (pid {left})"
            if left else f"{package} was gone after the force-stop and running "
                         f"again by the launch")
    return (f"not a cold start: {when}. The trace holds neither its process start "
            f"nor bindApplication")


def component(name: str | None) -> str | None:
    """An activity's component as one string whichever way it was written:
    `pkg/.Main` as `pkg/pkg.Main`. `am start -W` prints the short form
    (`com.sec.android.app.clockpackage/.ClockPackage` on an SM-F711B), a
    config may hold either, and the two have to compare equal. None for
    nothing, or for what is no component."""
    if not name or "/" not in name:
        return None
    package, cls = name.strip().split("/", 1)
    return f"{package}/{package}{cls}" if cls.startswith(".") else f"{package}/{cls}"


def activity_class(name: str | None) -> str | None:
    """The class of a component, `org.wikipedia.page.PageActivity` of
    `org.wikipedia.alpha/org.wikipedia.page.PageActivity`: what a trace's
    `performCreate:` slice names, and what the report shows."""
    full = component(name)
    return full.split("/", 1)[1] if full else None


def _launch(device: str, activity: str) -> dict:
    started = _run(["adb", "-s", device, "shell", "am", "start", "-W",
                    "-n", activity], timeout=120)
    info: dict = {}
    # `Activity:` is the one the launch ended on, which is not always the one
    # started: an app that opens a page read last, a login or an onboarding
    # by itself ends its launch there (#909).
    for said, field in (("TotalTime", "total_time_ms"),
                        ("LaunchState", "launch_state"),
                        ("Activity", "activity")):
        m = re.search(rf"^{said}:\s*(.+)$", started, re.MULTILINE)
        if m:
            value = m.group(1).strip()
            info[field] = int(value) if value.isdigit() else value
    if "activity" in info:
        info["activity"] = component(str(info["activity"]))
    # What `am start` says when it starts nothing, and exits 0 with:
    # `Error: Activity class {…} does not exist.` under `Error type 3`.
    error = next((ln.strip() for ln in started.splitlines()
                  if ln.strip().startswith("Error:")), None)
    if error:
        info["launch_error"] = error
    return info


@contextlib.contextmanager
def _swept(folder: Path):
    """`folder` gone when the block ends, however it ends."""
    try:
        yield
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _pull(device: str, out_path: Path) -> dict:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        _run(["adb", "-s", device, "pull", DEVICE_TRACE, str(out_path)],
             timeout=300)
    except KeyboardInterrupt:
        # Ctrl-C in the middle of the copy leaves part of a trace under the
        # repeat's name, and the next `analyze` would read it as one (#484).
        out_path.unlink(missing_ok=True)
        raise
    if not out_path.exists() or out_path.stat().st_size == 0:
        raise RunnerError(
            f"the trace did not arrive or is empty: {out_path}. "
            f"Check that perfetto is permitted on the device.")
    return {"path": out_path, "size": out_path.stat().st_size}


def _clear_device_trace(device: str) -> str | None:
    """The phone's copy of a recording that was pulled, removed (#1134).

    It used to go only when the next recording began, so the last one of a
    round stayed in /data/misc/perfetto-traces: a recording of the app's
    work, in a folder nobody looks in. The copy off the phone is what the
    round keeps, so a removal adb refuses fails nothing: returned is the
    line that says the copy stayed, or None."""
    try:
        _run(["adb", "-s", device, "shell", "rm", "-f", DEVICE_TRACE])
    except RunnerError as e:
        return f"the phone kept its copy at {DEVICE_TRACE}: {e.gist}"
    return None
