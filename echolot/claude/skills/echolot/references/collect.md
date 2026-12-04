# Capturing a trace

`echolot collect` does this for you. The commands below are what it runs, and
what to fall back on when you need something the runner does not cover yet.
With several scenarios in the config, `collect --scenario <name>` records
that one, with its runner keys and its name on the traces.
Run them as a script: a step that fails stops it, as it stops `collect`,
rather than pulling a trace an earlier run left on the device.

## Cold start

```bash
PKG=com.example.app
ACT=$(adb shell cmd package resolve-activity --brief $PKG | tail -1)

# Unquoted, so that $PKG below is the package set above.
cat > /tmp/trace.cfg <<EOF
buffers: { size_kb: 131072 fill_policy: DISCARD }
data_sources: {
  config {
    name: "linux.ftrace"
    ftrace_config {
      compact_sched { enabled: true }
      ftrace_events: "sched/sched_switch"
      ftrace_events: "sched/sched_waking"
      ftrace_events: "sched/sched_process_exit"
      ftrace_events: "sched/sched_process_free"
      ftrace_events: "task/task_newtask"
      ftrace_events: "task/task_rename"
      ftrace_events: "power/cpu_frequency"
      ftrace_events: "sched/sched_blocked_reason"
      ftrace_events: "thermal/thermal_temperature"
      ftrace_events: "thermal/cdev_update"
      atrace_categories: "am"
      atrace_categories: "wm"
      atrace_categories: "gfx"
      atrace_categories: "view"
      atrace_categories: "dalvik"
      atrace_categories: "binder_driver"
      atrace_categories: "res"
      atrace_categories: "database"
      atrace_categories: "aidl"
      atrace_apps: "$PKG"
    }
  }
}
data_sources: { config {
    name: "linux.process_stats"
    process_stats_config { scan_all_processes_on_start: true }
} }
data_sources: { config {
    name: "android.surfaceflinger.frametimeline"
} }
data_sources: { config {
    name: "linux.system_info"
} }
data_sources: { config {
    name: "linux.sys_stats"
    sys_stats_config { meminfo_period_ms: 1000 vmstat_period_ms: 1000 }
} }
duration_ms: 12000
EOF

# The screen on and unlocked: a launch behind the lock screen starts nothing
# that can be measured. A lock screen with a PIN is the user's to open.
adb shell input keyevent KEYCODE_WAKEUP
adb shell wm dismiss-keyguard
# HOME before the stop: an app stopped on screen can be started again at once
# for its activity, and the next launch is warm.
adb shell input keyevent KEYCODE_HOME
adb shell am force-stop $PKG
adb shell "i=0; while pidof $PKG > /dev/null && [ \$i -lt 50 ]; do sleep 0.1; i=\$((i + 1)); done"
# A wait for the device to cool goes here, after the stop, never before it.
# Then the process looked for once more: something may have started it.
adb shell pidof $PKG && adb shell am force-stop $PKG
adb shell rm -f /data/misc/perfetto-traces/t.pftrace
adb shell perfetto -c - --txt -o /data/misc/perfetto-traces/t.pftrace \
    --background-wait < /tmp/trace.cfg || exit 1
adb shell am start -W -n $ACT
adb shell 'while pidof perfetto > /dev/null; do sleep 0.5; done'
adb pull /data/misc/perfetto-traces/t.pftrace ./ && \
    adb shell rm -f /data/misc/perfetto-traces/t.pftrace
```

`am start -W` prints `TotalTime` — an independent check that the window in the
report is plausible. `LaunchState: UNKNOWN` with no `TotalTime` after a
`force-stop` is a launch the system measured no start for, most often behind a
dark or locked screen; on a screen on and unlocked the repeat is kept, and
past the first repeat `collect` reads its trace and says when the app crashed
while it started there (`adb logcat -b crash` has the stack; `analyze` leaves
it out under `crashed`). `WARM` or `HOT` after one is a process that was running
again by the launch: the trace holds neither its start nor `bindApplication`.
`collect` says `not a cold start` under such a repeat, sets its trace aside
as `<scenario>_iterNNN-warm.perfetto-trace` (out of the set, the paths it
prints and the `next` line) and records the repeat again. A set gets as many
re-recordings as it has repeats; past them it ends short, and the last line
says how many cold starts it holds of how many asked for. `adb logcat -b
events -d | grep am_proc_start` says what the system started the process for.
Given a set-aside trace among cold ones, `analyze` leaves it out and names it.

How each repeat started is kept beside its trace, under `launch` in
`<trace>.recording.json`: the state, the time, `cold`, and the lines said
under it. `echolot` prints it as the `starts` line, read off disk. Never
record again to read the repeats' lines back after cutting `collect`'s
output.

`collect` stops the app before `runner.cooldown`'s wait, not after it. Left
in front while the device cooled, the app had a job it scheduled come due by
the stop, and the system started the process for it at once: four in five
repeats after a wait began warm. Right before each recording `collect` looks
for the process again and stops one it finds; the repeat says `was running
again after the …s cooling wait (pid …), and was stopped again before the
recording`. That repeat is cold. Only a `not a cold start` line under it says
otherwise.

## What the config must contain

**`sched/sched_switch`** — without it there is no `thread_state`, which means
`runnable_starvation`, `uninstrumented_cpu` and `io_wait` go silent, and
`anr_risk` keeps only its slice source: a stall in code nobody traced drops
out.

**`linux.process_stats` with `scan_all_processes_on_start`** — the only source
of process names. Without it `process.name` is empty and the config matches
nothing.

**`atrace_apps`** with the package name — otherwise there will be no
application slices, only system ones.

**`android.surfaceflinger.frametimeline`** — a data source rather than an
atrace category, and the only thing `frame_jank` reads. Android 12 and up; on
older devices it does not exist, perfetto records the rest without complaining,
and the detector is silent. Silence there looks exactly like "no bad frames",
so check the Android version before reporting a scenario as smooth.

**`linux.system_info`** — one packet at the head of the trace: each core with
the frequencies it can run at. trace_processor groups the cores by them into
little, medium and big, and that is how `environment.cores` says on which
kind the app's CPU time went. Without it every core is of one unknown kind
and the report has no `cores`; a comparison does not count it as another
way of recording, since it moves no time.

**`aidl`** — the atrace category that names a binder call's method: the
server writes `AIDL::java::IPackageManager::getPackageInfo::server` inside
its reply, and `binder_txn`'s `detail` puts the method beside the process.
It also writes a slice around a native client's call in the app, which
takes the self time of the slice the call sits in, so a set recorded
without it compares as recorded differently.

## Callstack samples

`runner.sampling` adds a second buffer, after the first, and a sampler that
writes into it:

```
buffers: { size_kb: 131072 fill_policy: DISCARD }
data_sources: { config {
    name: "linux.perf"
    target_buffer: 1
    perf_event_config {
      timebase { frequency: 100 }
      callstack_sampling { kernel_frames: false }
    }
} }
```

No `scope { target_cmdline }` when the scenario starts the process. The
sampler judges a process once, by its name at its first sample, and a process
just forked from zygote still has zygote's: with the filter a cold start was
lost in four recordings of seven. A sampled round runs slower than a plain
one, so compare it only with another sampled at the same rate.

## What the app itself may be missing

Application slices only arrive if the app is **profileable or debuggable**. The
manifest needs:

```xml
<profileable android:shell="true" />
```

Without it the trace will hold system slices and scheduler data but not a
single `trace{}` from the code.

## Through a macrobenchmark

If the project has a module with `MacrobenchmarkRule`, the traces pile up by
themselves:

```
<module>/build/outputs/connected_android_test_additional_output/
    <variant>/connected/<device>/<Class>_<method>_iterNNN_<date>.perfetto-trace
```

`echolot collect` with `runner.mode: gradle` runs the task and gathers those
artifacts. On an emulator (`emulator-…`) it passes the `EMULATOR` suppress
itself and says so; the report then says the set was recorded on an
emulator, and `compare` refuses it against a phone's set — an emulator's
timings are the host's, fit to try the tool, not to measure. Running the
task by hand on an emulator needs the suppress, or the run refuses to start:

```bash
./gradlew :benchmark:connected<Variant>AndroidTest \
  -Pandroid.testInstrumentationRunnerArguments.androidx.benchmark.suppressErrors=EMULATOR,LOW-BATTERY,UNLOCKED
```

The task name is often ambiguous (the baselineprofile plugin adds flavours) —
`./gradlew :benchmark:tasks | grep -i connected` lists the options. A
variant the module's script turns off (`beforeVariants { variant.enable =
… }`, `variantFilter { setIgnore(true) }`) has no task: `echolot scan` drafts
one that remains, on the app build it installs, and says when the condition
is one it does not read. A
benchmark kept in an abstract class of a shared library runs in each test
module that extends it: `echolot scan` drafts that module, with a filter on
the class that runs. A variant built only with a Gradle property (`if
(!isBenchmarkEnabled()) { beforeVariants { … } }`), in the benchmark module
or the app module, is drafted with the property in `gradle_args`; the same
`if` inside the filter's lambda (`beforeVariants { if
(project.hasProperty("ci")) it.enable = false }`) reads alike, and the
benchmark module's `if`s are read in a build that passes the app's property. A
filter in an `if` on anything else may not run: its variants stay, said as
unsure.

A Compose app that ships `androidx.compose.runtime:runtime-tracing` names its
composables in the trace only when the run switches its Perfetto SDK on:
`-Pandroid.testInstrumentationRunnerArguments.androidx.benchmark.perfettoSdkTracing.enable=true`
in `runner.gradle_args`. Without it Macrobenchmark 1.5 recorded none. In the
other two modes `runner.compose_names: true` does it: `collect` switches the
app's SDK on for the set and off after it. With `reset_policy: none` it stops
nothing: a running app is switched on where it runs, on the screen it was
left on, and keeps the SDK until its process ends. An app on Compose 1.13 or
later writes the names through Tracing 2.0 instead: nothing answers the SDK's
broadcast, `collect` switches its `ConnectedProfilerTracingReceiver` on, and
after each repeat flushes the app's own trace and appends it to the repeat's,
one trace. A repeat whose app had already exited gets none and says so.
`runner.recomposition_tracing: true` adds why each composable recomposed, on
a debuggable 1.13 build only, and waits out the app's backlog after every
repeat. It is for causes and never for timing, and a report recorded with it
compares only with another so recorded. What the names do to a report is
under Compose in the naming reference.

Traces are written per iteration, but `collect` harvests into the set only
after the task succeeds: `.echolot/traces` keeps the previous set after a run
that failed halfway. What that run wrote is copied beside it, into
`.echolot/traces/<scenario>-failed-<when>/` under the benchmark's own names,
which name each test; the error lists them by test, whether each passed, and
the `echolot analyze` that reads one test's. The module's output directory
loses them on the task's next run. Under a test that failed, one line says
whether its kept traces reached the scenario's end anchor (or the name the
anchor check found in the code in its place): reached, the test failed after
the app got there and its own wait or selector is the likely cause; not
reached, the app is the suspect. Read that line before suspecting the app.

## While it runs, and when it fails

A macrobenchmark round is minutes of one command — a gradle build, then the
iterations. `echolot` (status) has a `collect` line while one is in flight:
`running: coldStart, 7/15 iterations, started 3m ago`, or, where gradle
drives them, where the round is: `the macrobenchmark, building the app`, then
`the macrobenchmark, on the phone, 7 launches recorded`, counted from the
traces the benchmark has written on the phone so far (`collect` lists its
folder there at most every ten seconds; the plugin pulls them only at the
end). Between two repeats that
`runner.cooldown` holds back, it adds what the wait is for, how long it has
run and its limit: `cooling: cpu 40.4 °C, waiting for 34, for 1:40 of up to
3:00`, a minute or two in which nothing else moves and nothing is stuck.
Outside a wait, in launch and command modes, it says the stage of the repeat
under way: `7/15 iterations, now recording`. A wait lasts at most
`timeout_s` (180 s by default) and ends sooner once the reading stops
falling. When the phone's screen timeout is
shorter than that, `collect` says so before the set: a wait that turns the
screen off stops the set at a PIN lock, and a longer screen timeout or Stay
awake while charging is the fix. `.echolot/log/collect.json` holds the wait in
numbers while it lasts: `cooling_sensor`, `cooling_c`, `cooling_target_c`,
`cooling_rest_c`, `cooling_since` (epoch seconds) and `cooling_limit_s`. Each repeat's stage is there too
(`stage`, from `stop`, `cool`, `trace`, `open` or `run`, `record`, `save`), with `stage_at` and what each kept repeat's
stages took (`took`). A run whose process is gone and
that never finished reads `interrupted`; one that failed reads `failed 2m
ago: …` with the line of the output that names the cause — the exception the
benchmark threw, say — and the fix when the failure is a known one, until a
newer set of traces exists. When a test failed, the cause is that test and
the first line of what it threw, read from the task's result file
(`TEST-<device>.xml` under `build/outputs/androidTest-results`):
`StartupBenchmark.startupWarm failed: java.lang.IllegalStateException: …`.

**What a failed or stopped round left** is listed at the end of its output,
under `Left by recordings that failed or were stopped, of no further use:`
— half a set, the macrobenchmark's copies in `build/` of traces it kept, a
recording still on the phone — each with its size, and `echolot clean`
deletes them. The list holds only what the round recorded it wrote
(`wrote`, `phone`, `built` in collect.json, filed in
`.echolot/log/leftovers.json`), never a complete set, a report's trace or a
path outside `.echolot/`. The `-failed-` folder is held until a round of the
scenario passes: read it first. `clean` asks on a terminal; an agent does
not pass `--yes` without the person's word, since a deletion is theirs.

**An app that is not on the device stops `collect`** in launch mode, before
anything is recorded: `<package> is not installed on <serial>`. Install the
build the scenario measures and collect again. An `Error:` from `am start`
after a launch, an activity that is not there, stops the set at that repeat
with the line. Neither used to: `am start` exits 0 either way, and the traces
held the device and no app. A gradle-mode round is the usual way an app goes
missing: the connected test task uninstalls the app it tested when it ends,
and the round says so, `[!] <package> is no longer installed on <serial>`.
Install the build again before a launch or command round. `echolot scan`'s
draft keeps the measured build installed with
`-Pandroid.injected.androidTest.leaveApksInstalledAfterRun=true` in every list
of `runner.gradle_args` (AGP 8.2 and later); add it to a config that lacks it.
The task still takes the app that was there off the phone first, its data with
it: on a person's own phone, say so before a gradle round.

**A phone that is not charging is said, and stopped under the floor.** Before
the set `collect` reads the phone's power with its screen. Not charging and
under `runner.min_battery` (25%, Macrobenchmark's mark) stops it before
anything is recorded: ask the person to plug the phone in; `runner.min_battery:
0` in local.yml records on battery anyway, when they choose that. Not charging
above it, or battery saver on, is one line, `[!] power: … is not charging,
49%`, and the set is recorded. A change between repeats, the cable out or
saver on, is said before the repeat that found it. A phone on its cable gets
no line: `charging` when its battery says it charges, `powered` when it holds
or is full; `compare` takes the two alike. Each trace's account keeps `power`,
`battery_saver` and `battery_level`, and `compare` warns (`recording`, `recording-mixed`) when
the sides, or one side's repeats, differ in them: record both sides on the
same power.

**`collect` records the build that is on the phone** in launch and command
modes, and builds nothing. After a change to the code — `echolot mark
--apply`, a marker added by hand, `mark --remove` — build and install the
variant the config measures before recording again: `mark --apply` ends with
the gradle task that does it. A round recorded without that measures the old
build. In gradle mode the macrobenchmark builds and installs the app itself.

**When the code has temporary markers, `collect` reads the build for them
first.** It picks every prefixed name out of the installed APKs' code on the
phone, and a build that lacks any of the code's markers stops it before
anything is recorded: `the build of <package> on <serial> lacks 1 of the 3
temporary markers in the code (AGENTTMP_x in <file>), so no trace of it would
hold it. Build and install the app with ./gradlew …, then collect again.` Do
exactly that: run the command it names, with the `-P` arguments that sign
the build where it gives them, then `collect` again. Where the words beside
it say this computer has no debug key yet, build any debug variant once
first. The arguments sign with the debug key in place of the build
script's own: a phone that has the app signed with another key refuses the
build with `INSTALL_FAILED_UPDATE_INCOMPATIBLE`, and uninstalling the app
deletes its data, so ask the person before you uninstall it. If a build made
from this code still lacks a marker, the file it is in is not part of that
build (a test source, another module or flavour): move the marker into code
the app runs, or take it out. `the build on the phone has all N temporary
markers in the code` is the line when it has them. In command mode a build
that lacks markers before the set is read again after the first repeat, since
the scenario may install the app, and the set stops there if it still lacks
them. `[!] whether the build on the phone has … could not be read` means the
phone's tools could not tell, and the set goes on; `analyze` then says it if
the traces lack the markers.

`analyze` says it afterwards both ways, at the top of the report: when none of
the code's temporary markers is in the traces (`markers.unbuilt`), and when
the traces hold markers that no string in the code makes any more
(`markers.removed`: the build on the phone was made before they were taken
out, and has none of the changes since). Either way, build, install, and
record again; read nothing off that round.

**The screen is `collect`'s to wake** in launch and command modes. Before the
set and before each repeat it reads the screen, wakes it when it is dark, and
dismisses a lock screen that asks for nothing, a line each. A lock screen with
a PIN, a pattern or a password stops it with `<serial> is locked (…)`: ask the
user to unlock the phone, and never type a PIN over adb. A screen that went
dark between repeats is said with whether the phone charges.
`stay_on_while_plugged_in` holds the screen on only while it does, and
`runner.cooldown`'s waits are long enough for the screen to time out.

**Run one iteration first** whenever the runner config is new or changed. In
launch and command modes that is `echolot collect -c echolot.yml -n 1`: one
trace, enough to see that the device, the activity or the command, and the
anchors work. In gradle mode `-n` does not reach the benchmark — it runs as
many iterations as its own `measureRepeated` asks for, and `collect` says so —
so narrow the task instead: one test through
`-Pandroid.testInstrumentationRunnerArguments.class=<Class>#<method>` in
`runner.gradle_args`. A wrong variant or a device that refuses fails after the
whole build either way, and once is enough to find that out.

A failure prints the lines that matter from both of gradle's streams — the
instrumentation's own exception lives on stdout, "What went wrong" on stderr.
Gradle's reason is kept whole: every line under `* What went wrong:`, as it
indents them, and the advice under `* Try:` about this failure (`Run this
build using a Java 21 or newer JVM`). Everything the task printed is in
`.echolot/log/gradle.log`, which the error names on its last line: read it
there rather than running the task again.
`.echolot/log/runs.jsonl` keeps it as the run's `error`: the line that names
the cause and the fix first, then as much of the full message as fits in 800
characters.

A round can also end well and write no trace: the connected test task prints
that an APK did not install, runs no test, and ends `BUILD SUCCESSFUL`.
`collect` then names the APK, the phone's reason and its fix:

```text
collection error: gradle finished, but `app-release-unsigned.apk` did not install on the phone, so the benchmark did not run and wrote no trace. The phone said: INSTALL_PARSE_FAILED_NO_CERTIFICATES: …
```

An unsigned release build (its build type sets `signingConfig = null` where
the keys are not, or nothing gives it a signingConfig) is signed with the computer's debug key by four items in
`runner.gradle_args`, in the scenario's own list where it has one, since that
list replaces the shared one: `-Pandroid.injected.signing.store.file=` and the
absolute path of `~/.android/debug.keystore`,
`-Pandroid.injected.signing.store.password=android`,
`-Pandroid.injected.signing.key.alias=androiddebugkey`,
`-Pandroid.injected.signing.key.password=android`. The error prints them with
this computer's path. The key changes who signed the build, not how fast it
runs.

Five failures come with what fixes them, each learned on a real device:

| the line says | what it is | the fix |
|---|---|---|
| `Perfetto SDK` / `binary verification` | the SDK half of the tracing could not be set up in the app — a stale `libtracing_perfetto.so` in its code_cache | reinstall or `pm clear`; or `-Pandroid.testInstrumentationRunnerArguments.androidx.benchmark.perfettoSdkTracing.enable=false` in `runner.gradle_args` — the atrace half still carries the app's sections |
| `ERRORS (not suppressed): EMULATOR, …` | the benchmark refuses the device or its state | fix the state, or `…androidx.benchmark.suppressErrors=` with the names it lists, `EMULATOR,LOW-BATTERY` for one |
| `No online devices found` | gradle found no device it could use | `adb devices`; with several attached, `--device` or `runner.device` picks one — `collect` hands it to gradle as `ANDROID_SERIAL`, so it has to be one `adb devices` lists |
| `INSTALL_PARSE_FAILED_NO_CERTIFICATES` | the APK is not signed, and a phone installs no APK that is not | the four signing items above in `runner.gradle_args`, or the keys the build script signs with |
| `INSTALL_FAILED` / `signatures do not match` | the APK did not install | uninstall the app from the device first — a build signed differently cannot go over the one that is there |

## For calibration

`echolot calibrate` expects **repeats of one scenario** on a known-healthy
build. Mixing a cold start with a minute of scrolling yields thresholds for
nothing; the command warns when the windows diverge more than twofold. With
several scenarios in the config, `--scenario` says which one the traces are,
as for `collect` and `analyze`, and the section it prints is that scenario's
own, `scenarios.<name>.detectors`, to go under it.

On a phone, record them with `runner.cooldown: true`. Repeats recorded back to back
warm the device, and the set drifts slower repeat by repeat: thresholds taken
from it carry the heat as well as the app.

Between repeats: `force-stop`, never `pm clear`. Wiping data changes the
scenario rather than repeating it.
