# echolot.yml — the contract between the engine and the project

It lives in the Android project root and is committed. Read it like
`gradle.properties`: one tool per machine, the binding to a project inside that
project's repository.

Machine-local things go into `local.yml` next to it: `runner.device`, the
serial of the phone on this desk, and `toolchain.tp_binary`, a path to your
own `trace_processor_shell` — `~` is expanded, and a relative path is taken
from the config's directory, as for `project.mapping`. It belongs in `.gitignore`, and `echolot init`
adds it there when the project is the root of a git checkout. The merge is
recursive and local wins, key by key inside a section — but a list is a value
like any other and is replaced whole: a `runner.gradle_args` in local.yml
drops the committed arguments rather than adding to them. When local.yml is
applied, the CLI says so on stderr. `echolot ui` writes `runner.device` there when a device is picked on its
start page, changing that one line and no other.

Both files hold only these sections: `project`, `scenario`, `scenarios`,
`runner`, `detectors`, `instrumentation`, `domains`, `loop`, `threads`,
`toolchain`, and the older `tp_binary`. Any other key is refused by name, as
is an unknown key inside `scenario:` and the same key written twice in one
block. `scenario:` holding scenario names, each with its own `start` and
`end`, is said to belong under `scenarios:`. `project.package` and
`project.process` are one name each, written as text. Keys that start with
`_` are setup's notes and are never refused.

`echolot` and `echolot status` make the checks `analyze` makes before it
opens a trace, for every scenario: the process or package, each anchor, each
`budget_ms`, and the thresholds. A config `analyze` would refuse, an empty
file included, is said on the `config` line, and the next step is to fix it.

## What the code reads today

```yaml
project:
  package: com.example.app
  process: com.example.app     # GLOB over process.name
  root: ../app                 # the checkout, when the config is kept outside it (default: the config's directory)
  mapping: app/build/outputs/mapping/benchmark/mapping.txt   # a minified build's R8 map
  install: ./gradlew :app:installBenchmark   # builds the measured build and puts it on the phone

scenario:
  name: coldStart
  start:
    name: "bindApplication"
    _source: derived           # derived | confirmed_by_user | default
    _evidence: "probe: top slices, 245 ms on main"
  end:
    name: "Choreographer#doFrame*"
  budget_ms: 2500              # written into the report, never a gate, see below

runner:
  mode: launch                 # launch | command | gradle
  iterations: 5
  duration_ms: 12000
  reset_policy: force-stop     # force-stop (cold) | none (nothing between repeats)
  environment: true            # record CPU clock, thermal, memory
  sampling: false              # callstack samples, in Hz; true is 100

detectors:
  main_thread_block:
    min_slice_ms: 26.6

instrumentation:
  allowed: ["app/src/main", "feature/*/src/main"]
  temp_prefix: AGENTTMP_
```

There is no `project.source_root` since 0.21.0: placing a row, the leftover
check and `mark --remove` walk the whole checkout, which `project.root` names.
A config that still has the line is refused, and every command says the file
and the line: take that line out.

### `project.process`

A GLOB, not an exact name. An app usually has several processes
(`:pushservice`, `:webview`), and `com.example.app*` catches them all. The CLI
takes the largest by slice count and **says so** — on stderr, each process by
its pid, name and slices, with when it began or ended inside the recording,
and in `report.json` as
`process_alternatives`. If the wrong process is being analysed, narrow the
mask.

Two kinds of match are not other processes. A fork that still carries its
parent's name has not run a program of its own yet: a native helper the app
starts by fork and exec, as Crashpad does, lives some 60 ms under the app's
exact name. It is the app's, and is left out. Processes of one name and uid
that lived one after the other are the app's process, which died and was
started again inside the recording; one life is read, and `window.restart`
says which and why (`echolot guide report-checks`). There is nothing to
narrow: a start anchor in the scenario chooses the life it is first in.

A macrobenchmark's own process is one of those the mask catches when the
benchmark module's package begins with the app's, as Android Studio's
`com.example.app.benchmark` does; so is the app's own debug build, which
`applicationIdSuffix ".debug"` installs beside the release one as
`com.example.app.debug`. `echolot scan` then drafts the app's process by its
exact name, `com.example.app`, and keeps the mask only where a manifest of
the project declares another process of the app (`:remote`), which only the
mask reaches; its `_evidence` says which, and names the packages the mask
also reaches. A GLOB cannot leave one name out and keep the rest.

### `project.mapping`

The R8 or ProGuard `mapping.txt` of the build that was recorded, for a
minified build. Its sampled frames come back as `a.b.c`, and `analyze` hands
this file to trace_processor, which names them back in every report the
build gives. Optional; without it, names stay as recorded. A relative path is
taken from the config's directory, and R8 writes the file to
`build/outputs/mapping/<variant>/mapping.txt`.

`echolot scan` names it in the config it drafts when the variant to measure
is minified: its build type sets `minifyEnabled`, in the app's script or in
a plugin of the project's `buildSrc` or `build-logic` the script applies, or
starts with `initWith` from one that does, or is the `benchmarkRelease` the
`androidx.baselineprofile`
plugin adds, minified as `release` is. The file is written when the variant is built, so it may
not be there yet: `gradle` mode builds the variant with the first collect,
and in `launch` mode the person does. A mapping not there yet is said on
stderr and at the top of the report, `config.mapping.found` is false, and
the report is made without it. Build the variant and analyze again; do not
remove the key.

It needs no `project.package`: the mapping names back the frames of
whatever package the build was installed under, a benchmark build's suffix
and all. `analyze` keeps the packet it makes of the file in
`.echolot/cache/mapping/`, so the next run of the same build does not read
the mapping again. The mapping has to be **this** build's: one
from another build renames the frames it happens to match, wrongly, and leaves
the rest. The report's header warns when a tenth or more of the app's sampled
methods read as minified, with a mapping and without one; fewer than that is
code that arrived minified, as some SDKs ship, and no mapping of this build
names it.

The same file names back the frames the runtime writes as text, which
trace_processor never sees. `analyze` retraces both sides of a lock slice
before placing them, and such a place carries `retraced: true`. `echolot anr`
takes `--mapping`, or reads this key from the config under `--root`, and
`mark --from-anr` reads it from its config. A lock frame the mapping has no
place for is the sign of another build's mapping, and the header warns from a
tenth of them. Frames named after a mapping, `r8-map-id-<id>`, are named back
only when that is this mapping's `pg_map_id`. A build that kept its names is
told by the samples: the mapping names back none of them, and the header
says the build may not be minified at all, and then it needs no mapping.

### `project.install`

The command that builds the measured build and puts it on the phone, as
typed in the config's folder. Optional. In launch and command modes
`collect` records the build that is there, so each round of an investigation
after a change to the code needs it. The agent `echolot ui` starts is told
it in its request, and the screen before **Start** names it; where the
config names none, both say the agent has to find out how a signed build of
the variant is installed. `mark --apply` and the stop of a `collect` whose
build lacks the code's markers name it too, in place of the task `scan`
reads.

`echolot scan` drafts it in launch mode from the build it names first: the
install task of the variant measured, `./gradlew :app:installRelease`, and
where `scan` reads that build as unsigned on this computer, the same task
with the four `-Pandroid.injected.signing.*` arguments that sign it with this
computer's debug key. It drafts none where it would be a guess among more
builds than anyone picks from, and none in gradle mode, where the
macrobenchmark builds and installs the app itself. A project whose release
signing is done outside its Gradle config writes its own: the task with the
properties that sign it. The agent may run only `echolot`, `./gradlew` and
`adb`, and a command that starts with anything else is refused; the screen
before **Start** says so.

An install compiles the app anew, and not always the way the rounds before
it ran. The agent's request names the compile state the report's
recordings ran with and, for a filter that is not a profile's, the command
that puts it back, `adb shell cmd package compile -m verify -f <package>`;
`analyze --hunt` says when a round ran the app compiled otherwise than the
round before it (`[!] round 2 ran the app compiled …`).

### `scenario.start` / `scenario.end`

The slice name as the trace has it, or a GLOB over it: an anchor matches the
slice of its very name and the slices it matches as a GLOB, so a name with
brackets, `[render] DrawFrame`, is written as `probe` shows it. Start is the
first occurrence. End is where the **first** anchor starting after that ends.

A thread's section or an async one — `Trace.beginAsyncSection`, which is what
an app's own markers usually are, and what a macrobenchmark's end marker
almost always is: a span that opens on one thread and closes wherever the
screen was first drawn. Such a section belongs to no thread; `probe` and
`names` list it under the thread name `(async)`, the anchors match it, and
the detectors never see it.

Both are optional: without them the window runs from the process's first slice
to where its last one ends, or to the end of the recording when one of them
never closed. For a trace from a macrobenchmark that is fine — it has already
cut out the measured block.

An end anchor that never closed — the scenario had not reached its end when
the recording stopped — runs the window to the end of the trace as well, and
the report says so: `window.end_anchor.unfinished` is `true`.

Names like `Choreographer#doFrame 55112` carry a vsync number that changes from
run to run. Such an anchor needs a wildcard.

**An anchor that did not match makes the report lie silently**, which is why
the CLI puts `matches` into `window`. Check it before drawing conclusions.

Before a round, `echolot` and `collect` hold each anchor against the code: a
line marked `!` names one that no Kotlin or Java string holds, with what the
code has that reads like it. Put that name in the config before `analyze` —
ask the person first when it is `_source: confirmed_by_user`. One with
nothing alike in the code is a question, a library's section or a marker
gone: one recording and `echolot probe` on it answer it.

### `scenario.window`

How the app opens is the one scenario whose window nobody has to name:

```yaml
scenario:
  name: coldStart
  window: launch
```

The window is the launch as the platform records it. It starts at the intent,
before the app's process exists. It ends at the later of two moments: the
launch's end, which is the first frame, and the end of the app's first
`reportFullyDrawn()` call on its main thread after the launch began. Where the
app's own slice of that call is missing, system_server's record of it is read
instead (`ActivityManager:ReportingFullyDrawn <package>`). An app that never
makes the call gets a window that closes at the launch's end.

Nobody chooses between the two ends. The trace decides, and the report says
by which rule: `window.defined_by` is `launch+reportFullyDrawn` for an app
that called it, `launch` for one that did not. A call that came before the
first frame is the same window, closed at the launch's end, and counted
(`window.before_first_frame`, `before_first_frame_runs`): an app that calls
it once its content has loaded races its first frame, and a change that
delays that frame moves the race (#1279).

A start the app hands over after its first frame runs on (#1008): a splash
that draws a frame, then starts the main activity by itself and finishes, is
a second launch for the platform (`completed-same-process`). The window runs
through each launch of the same app that begins after the one before ended,
with no input to the app between them, while the activity the one before
ended on is destroyed once the next is under way. It closes at the last such
launch's end, or on `reportFullyDrawn()` after it, and `window.defined_by`
is `launch+handover`; `window.handover` names the activities and where the
first frame was. A screen the app opens over its main one, which stays
beneath it, is not followed.

A window that closed on a first frame is measured past its end too:
`window.after` says how many frames the app drew after it, over how long,
with how much of the main thread, and which `WebView` or surface first drew
then. Where the main thread's time there reaches 100 ms, the header says so
and names the two ways to end the window on the content: `reportFullyDrawn()`
in the app, or `start: bindApplication` and an `end` anchor in place of
`window: launch`. The window itself is not moved.

`window` takes the place of `start` and `end`: a scenario holds a window or
anchors, and one with both does not load. It is written as the word, or as a
block with `name: launch` beside `_source` and `_evidence`, the way an anchor
is. Besides `launch` there is `whole`, below; any other scenario names its
anchors. `echolot scan` drafts it for an app with a launcher Activity and no
macrobenchmark, together with `runner.mode: launch`. It drafts it too, with
`runner.mode: gradle`, for a macrobenchmark class that measures the launch:
one that constructs `StartupTimingMetric` and names no `TraceSectionMetric`.
A class that names a section keeps the section as its `end`, and one that
only sets `StartupMode` keeps an `end` to pick. A class that constructs
`FrameTimingMetric` and not `StartupTimingMetric` gets `window: whole`, below:
each trace it writes is one repeat of its measure block.

`budget_ms` is held against this window as against any other. It starts at
the intent, about 0.14 s before `bindApplication` on the launches it was
measured on, so a limit chosen for a window cut from `bindApplication` is a
limit for a shorter stretch.

The trace has to hold the launch, which it does when the app is started
inside the recording: `launch` mode does that, and so does a startup
macrobenchmark. `analyze` refuses a trace with no launch of the process, and
names it; when a permission dialog took the launch, it says so and names the
`pm grant` command; when the app's process ended before its first frame, it
says the app crashed while it started, and `adb logcat -b crash` on the phone
has the stack (`crashed` in `report.json`). In a set it leaves such a trace out instead, and one with
no process the mask matches under any window, while the traces with a window
are more than half of the set: `Left out: …` under the report's Traces line,
`no_window` in `report.json`. When the mask took another process in the app's
place, the benchmark's own, the sentence names it and says the app's process
is not in the trace under its name: a name cut to its last fifteen characters,
which `project.process = '*<last fifteen>'` also matches. Where the mask
matches no process and one alone carries the last fifteen characters of the
mask's name, that one is read as the app's, and `environment.process_matched`
says so; two or more are left out, and the line on stderr says the mask left
them out. When the process was
brought to the front more than once in one trace, the window is its first
launch.

Two launch windows that closed differently are two measurements, and so are a
launch window and an anchored one, though the scenario's name is the same.
`compare` refuses such a pair. When a change adds or removes the app's
`reportFullyDrawn()` call, name `start` and `end` for that comparison, so that
both sides are cut the same way.

`window: whole` takes the whole trace, its first moment to its last, for
recordings made outside any scenario (#519): `window.defined_by` is `whole`.
It takes no `budget_ms`, which is refused beside it: the recording is as long
as somebody let it run. For a single trace there is no need to write it:
`analyze <trace> --whole-trace` measures it as a scenario of its own called
`whole-trace`, on the top-level thresholds, into `.echolot/out/whole-trace`.
Use that, not an edit of the scenario's anchors, for a trace of another
journey. `compare` refuses a whole-trace report against any other window.

`analyze <trace> --range <start>..<end>` takes a stretch of one trace as the
window (#1256): raw trace timestamps in ns as Perfetto shows them, or
`500ms..900ms` from the trace's start. The scenario's process and thresholds
apply, its anchors and `budget_ms` do not; `window.defined_by` is `range`. It
is a look: into `look/` beside the latest report, filed as a look under
`--hunt`. Refused with a set of traces, beside `--whole-trace`, in the wrong
order, or outside the trace. Use it, not temporary anchors, for a spike or
an idle gap seen in Perfetto.

### `scenario.budget_ms`

What the scenario may take, in milliseconds. `analyze` writes it into
`report.json` as `budget_ms`, and the plain reading (`verdict`, and
`echolot report --plain`) sets the window against it. A number above zero;
anything else is refused when `analyze` starts. There is still **no
performance gate**, deliberately, and none is planned: do not build logic on
it and do not expect a run to fail when it is exceeded.

The question a budget answers — "did it get slower" — is already answered by
the benchmark that produced the trace, and thresholds evaluated on a shared CI
runner fire on properties of the runner. What echolot contributes is the other
question, *where* the time went, so in CI it belongs after the gate rather than
in it: `doctor -q` as a precondition, then `analyze`, with `report.json` kept
as a build artefact for whoever asks later.

Keeping the field is still worthwhile: it records what the team considers
acceptable, and it survives a change of device better than memory does. Left
out, the verdict says that no limit is set instead of judging the launch.

### `scenarios`

Several journeys in one config: a cold start and a feed scroll, each with its
own window. `scenarios:` takes the place of `scenario:`; a config with both
does not load.

```yaml
scenarios:
  cold_start:
    start: {name: "bindApplication"}
    end: {name: "Choreographer#doFrame*"}
  feed_scroll:
    start: {name: "feed_scroll_start"}
    end: {name: "feed_scroll_end"}
    runner:                    # the runner keys this scenario changes
      mode: command
      command: "adb shell input swipe 500 1500 500 300 600"
      reset_policy: none       # nothing between repeats: the app stays where it is
```

`cold_start` ends on the first frame after `bindApplication`, whichever
activity drew it. An app that starts through a trampoline (a splash that only
starts the main activity and finishes) draws one empty frame first, and the
window closes on it; the report warns, as `window.end_anchor.trampoline`. End
it on a slice of the screen meant, or use `window: launch`, which runs on
through a hand-over.

A swipe takes its last number as its length in milliseconds: 400 or more,
since a shorter one lands as a tap on a loaded phone. A scroll may also keep
no `start` or `end`, and the whole recording is then the scenario, with
`duration_ms` longer than the script; or it is the project's own
frame-timing macrobenchmark (`FrameTimingMetric`) in `gradle` mode, which
`echolot scan` lists among the benchmarks. For a benchmark module with
several classes `scan` drafts `scenarios:` itself, a scenario for each named
after its class, the class filter in that scenario's `runner.gradle_args`,
the cold start first; a class whose tests start the app in different ways
(`StartupMode`, `CompilationMode`) is a scenario for each test instead,
named after it, its filter `<Class>#<test>`, closest to what users run first:
a cold start, and of those the test that compiles the app with its baseline
profile; a frame-timing class's window is `whole`, since the
sections its test writes (`trace(…)`, `traced(…)`) are slices of the
benchmark's own process, not the app's. A question about a journey no
scenario measures gets one of these before it is hunted, never the one
scenario there is.

Each key is the scenario's name, and its traces carry it:
`feed_scroll_iter000.perfetto-trace`. A name is letters, digits, `_`, `.` and
`-`. Under it goes what `scenario:` holds — `start` and `end` or `window`,
`budget_ms` — less `name`, a `runner:` whose keys are laid over the top-level `runner:` for
this scenario alone (a list such as `gradle_args` is replaced whole), and a
`detectors:` of its own, laid over the top-level one the same way. Anything
else under a scenario is refused.

`collect`, `analyze` and `calibrate` take `--scenario <name>`. Without it they
take the first scenario in the file and say so on stderr, naming the others.
Pass the flag whenever the config names more than one: a second scenario is
the one most easily measured by mistake. Inside an open investigation the
default is its scenario instead of the first — `echolot hunt --scenario
<name> "<q>"` opens one on a scenario — and the flag still wins. `status`
lists every scenario with its traces and latest report, and its next step
carries `--scenario` for the one it is about. Each scenario keeps its own latest
report, in `.echolot/out/<scenario>/` unless `-o` says otherwise, and the
report names its scenario; `report` and `compare` take `--scenario` too.
`calibrate --scenario` prints that scenario's own `detectors:` (see
`detectors` below).

### `runner`

`mode: launch` drives the scenario itself: HOME, force-stop, the cooldown if set,
a last look for the app's process, record, `am start -W`.
`mode: command` lets something else drive it (adb input, uiautomator, maestro,
your own script) while the trace records around it. `mode: gradle` runs a
macrobenchmark task and gathers the traces it wrote.

`reset_policy` is `force-stop` or `none`. `pm clear` is deliberately
unsupported: wiping data changes the scenario rather than repeating it.
With `none` nothing in the set stops the app, `compose_names` included: a
scroll scenario finds it on the screen it was left on.

`environment: true` records what the device was doing to the app while the
scenario ran — CPU frequency, thermal throttling, free memory, and why a
thread went into uninterruptible sleep. That last one carries two things: the
disk flag, which `io_wait` reads, and the kernel function, which comes back
empty on a production kernel and is named only on a userdebug one. It reaches
the report as `environment`, and `compare` reads it to tell a slower machine
from a slower app. Turning it off is for a device whose buffer overflows; the
report then says the device state was not recorded, which is a different
answer from "it held steady" — and `io_wait` goes silent, having no disk flag
to read.

`sampling` adds a callstack sampler to the recording: a number is the rate in
Hz, `true` is 100. It is off by default because it slows the app — on a cold
start of about 1.4 s, by some 190 ms at 100 Hz — so a sampled round compares
only with another sampled at the same rate, and `compare` warns when two are
not. The report's `environment.sampling` says whether a sampler ran and how
many of this process's samples came with a stack, and warns about the three
ways it comes back empty. Do not turn it on for one round of a comparison.

Every key the runner reads, and where it applies:

| key | mode | default |
|---|---|---|
| `mode` | every | `launch` |
| `iterations` | launch, command | 5; `collect -n` overrides it |
| `duration_ms` | launch, command | 12000 — the recording, not the scenario |
| `reset_policy` | launch, command | `force-stop` |
| `warmup` | launch, command | 0; launches before the round that are not recorded. `collect` says when repeat 1 is the first launch since the app was installed, which runs slower; `warmup: 1` makes that launch unrecorded. Kept beside each trace, and `compare` warns when two sides differ in it |
| `environment` | launch, command | `true` |
| `sampling` | launch, command | off; `true` is 100 Hz |
| `atrace_categories` | launch, command | `am wm gfx view dalvik binder_driver res database aidl` |
| `buffer_kb` | launch, command | 131072 |
| `device` | launch, command, gradle | the one device attached; `collect --device` overrides it. In gradle mode it reaches gradle as `ANDROID_SERIAL`, and without it the connected tests run on every device adb lists. Belongs in local.yml |
| `activity` | launch | the launcher activity of `project.package`, asked of the device. A component, `pkg/Class`, or a class's full name, started in `project.package`; `scan` writes the latter. Where the device has several launchers, `collect` stops and lists them |
| `command` | command | none — the mode needs it |
| `gradle_task` | gradle | none — the mode needs it |
| `gradle_args` | gradle | none |
| `gradle` | gradle | `./gradlew` |
| `project_root` | gradle, launch | the config's directory; a relative path is taken from there, as `-o` is. Launch mode reads the app's manifest there only to name its own launcher when the device has several |
| `timeout_s` | gradle | 3600 — the whole gradle run, build included |
| `cooldown` | launch, command, gradle | off. `true`, or a block: `max_c`, the °C each repeat waits for at least (none by default); `sensor`, one of `cpu`, `gpu`, `skin` (from the thermal HAL) or `battery` (from `dumpsys battery`), by default `cpu` where the phone has one and `battery` otherwise; `timeout_s`, 180 a repeat. The target is the reading before the set + 2 °C, or `max_c` when higher. A wait also ends once the reading fell less than 0.3 °C in the last minute. In gradle mode once, before the task, and only `max_c` gives a wait there. Belongs in local.yml |
| `fixed_performance` | launch, command, gradle | off; `true` asks for the platform's fixed performance mode and says whether any frequency limit moved |
| `airplane_mode` | launch, command, gradle | off; `true` turns the radio off while the set runs |
| `brightness` | launch, command, gradle | none; a screen level from 0 to 255, auto-brightness off |
| `min_battery` | launch, command, gradle | 25. A phone not charging and under this percentage stops `collect` before anything is recorded; `0` turns the check off. In gradle mode only when the phone can be told. Belongs in local.yml |
| `compose_names` | launch, command | off; `true` switches a Compose app's Perfetto SDK on for the set, so that `runtime-tracing` names its composables in the traces, and off after it. On Compose 1.13 and later it is Tracing 2.0, and the app's own trace is appended to each repeat's. With `reset_policy: none` a running app is switched on where it runs and never stopped for it; one not running is switched on for its next start. In gradle mode it is the benchmark's flag, `perfettoSdkTracing.enable=true` |
| `recomposition_tracing` | launch, command | off; `true` records why each composable recomposed, Compose 1.13+ and a debuggable build only, and switches `compose_names` on with it. Debugging only: composition runs several times slower, and `compare` refuses such a round against one without. After each repeat `collect` waits until the app has written its trace out |

In gradle mode the macrobenchmark makes the recording, so the keys that shape
one — `environment`, `atrace_categories`, `buffer_kb`, `duration_ms`,
`reset_policy`, `sampling`, `warmup` — do not apply, and `collect` says so when it finds
them set.

The last four keys hold the device still around a set, and `collect` puts
back whatever it changed when the set ends, a failed one included. `cooldown`
is the one that matters on a phone: recorded back to back, a repeat starts
with the throttle the one before left on, and the set drifts slower repeat by
repeat (on an A51, from 2066 to 1915 MHz over eight launches; with the wait,
2032 to 2049). `cooldown: true` is the setting to reach for: it waits for the
phone's own reading before the set + 2 °C, which it always gets back to, while
a `max_c` under where the phone rests with its screen on is never reached. A
sensor named that the device does not have stops `collect` before anything is
changed. A wait ends at the target, once the reading stops falling (less than
0.3 °C in a minute), or at `timeout_s` (180 s); the last two record the repeat
as it is, and the report's `environment` shows how hot it ran. The thermal
HAL's sensors are smoothed and lag the cores: a `max_c` goes a little above the
sensor's reading at rest. `airplane_mode` changes what an app that goes to the
network does at start, so record the rounds of one comparison alike.

### `detectors`

Thresholds, per detector, and nothing else. Naming one leaves the rest
running on the numbers they shipped with — you do not have to list them all
to tune one.

To turn a detector off, say so:

```yaml
detectors:
  main_thread_block:
    min_slice_ms: 26.6
  frame_jank: false        # this device has no frame timeline
```

`false` is the only way out. Before 0.6.0 the section doubled as an allowlist,
so a config naming six detectors ran six — and on a real project four sat out
three runs in a row because a calibrated section had been tidied.

The values override the `@param` defaults in the `.sql` files, and each has to
be the kind its default is — a number for a threshold, a string for a mask.
A value of the wrong kind, a parameter the detector does not have, or a name
under `detectors:` that is no detector stops `analyze` and `calibrate` with
exit 2 before any trace is read. An entry with nothing under it, such as one
`calibrate` printed with only comments, tunes nothing. Besides numbers they include
name masks: a parameter with `name_glob` in its name masks the slice name
(`name_glob_alt` too), one with `skip_glob` is an exclusion. A mask matches
the slice of its very name too, as an anchor does. They live in the
config because ART names things differently across Android versions, and
adapting to a device must not require editing a query.

`repeated_work.marker_prefix` decides which names may come back as a near
miss. It follows `instrumentation.temp_prefix`, so a project that changes its
prefix changes it in one place; a value set here under `detectors:` still wins.

Thresholds are not picked by hand: `echolot calibrate` derives them from
healthy runs and prints a ready section with the reasoning attached, which
can replace this one whole: it carries over every `false` and every value it
did not measure.

**A scenario's own.** Two journeys of one app can differ two- or threefold in
what is normal for them, so thresholds calibrated on one hide rows in the
other or list the other's normal run. In a config with `scenarios:`, a
scenario may carry `detectors:` under its name, laid over the top-level one
for it alone, a threshold at a time: what it names wins, what it leaves out
comes from the top, `false` turns a detector off for that scenario, and
thresholds turn on one the top turned off.

```yaml
detectors:                     # every scenario's: masks, switches
  binder_txn:
    skip_glob: "*async*"
scenarios:
  cold_start:
    start: {name: "bindApplication"}
    end: {name: "Choreographer#doFrame*"}
    detectors:
      main_thread_block:
        min_slice_ms: 17.8
  feed_scroll:
    detectors:
      main_thread_block:
        min_slice_ms: 21.5
```

With `scenarios:`, `calibrate` prints `scenarios.<name>.detectors` for the
scenario it measured, to paste under that scenario: it carries over what the
scenario's own section holds, and leaves the top-level one where it is. A
threshold its runs gave no number for, which the top sets, is written as the
default with `# kept the default over the … in detectors:`, so that another
scenario's number does not reach this one. A report says whose numbers it ran
on: `params_source` is `scenario` for the scenario's own (see the report
reference). A config with one `scenario:` keeps its thresholds in the
top-level `detectors:`, and `detectors` under `scenario:` is refused.

### `instrumentation`

Where the agent may write temporary markers, and what to prefix them with.
`mark` reads both. A candidate outside `allowed` is still listed but not
applied, and its row says to mark the nearest allowed caller instead — which
caller that is, `mark` does not say. Each entry is compared path segment by
path segment, globs included: `feature/*/src/main` covers the main sources of
every module directly under `feature/`, the form `scan` writes. `./app/src/main`
is `app/src/main`, `.` is the whole project, and an empty list allows every
place. `--remove` does
not go by the prefix: it deletes the lines `--apply` wrote, recognised by the
`// echolot:mark` tag and their exact shape, and lists any other line carrying
the tag, with its file and line, for you to clean by hand. `compare` reads the
prefix too, to tell rows that appeared because markers were added between the
rounds from rows that appeared because the app did something new.

### Provenance

`_source` and `_evidence` give three things: a human sees what to double-check,
an agent knows that `confirmed_by_user` is untouchable, and when debugging you
can see where a piece of nonsense came from.

Untouchable holds inside a hunt too. A confirmed value that looks wrong — an
anchor that matched nothing in any run — is a question for the person, with
the matches and the candidates `echolot probe` lists; the loop stops there
instead of changing it. An investigation records the confirmed values when it
opens, and `analyze` inside it says when one no longer holds.

**The rule:** every field is justified by a finding. A slice name only if it
was found in the code or in the trace, with a `file:line` or a table row.
Nothing found — write `null` and say so out loud, do not invent something
plausible. For an anchor that is `end: null`, or `name: null` in its block
beside `_source` and `_evidence`: either means no anchor, and the window runs
to the end of the trace.

## What the agent reads, and the code reads in two places

```yaml
domains:                        # the slice-to-code map
  - slice: "collection_mapping"
    module: ":feature:collection"
    hint: "CollectionMapper.kt — entity→domain"

loop:
  max_rounds: 3
  on_exhausted: report

instrumentation:
  cleanup: always               # the agent's; no code reads it
```

`domains` is the central abstraction: it turns a marker into a hypothesis
without scanning the repository blindly, and blind scanning is the main context
eater. `echolot domains` pre-fills it from the sources — literals inside
tracing calls, and names kept in a `const val` and passed to the project's
own wrapper (`AppTraces.start(LOAD)`), which is how most apps that
name their markers write them. A hint ending in `via X` says the literal is
not on that line: `X` is.

`analyze` reads `domains[].slice`: every name listed there — the slice of
that very name, and the ones it matches as a GLOB — is measured in the
Markers table of each report whatever the detectors say, and one the window
never held is listed as absent. `module` and `hint` are for the reader alone.

`loop.max_rounds` is the one number a human sets to bound a hunt. Stopping is
not left to the agent's judgement: it has no goal of its own to economise.
`reflect` reads it too, to say whether a hunt went past it.

`instrumentation.cleanup` sits in a section the code reads and is the one key
of it the code does not. It is the agent's: `perf-hunter` takes out every
`AGENTTMP_` marker before it returns, on success and on running out of rounds
alike, and SKILL.md has the ones a previous investigation left behind taken
out before the next one starts. `always` is what the two of them do whatever
the key says, so another value changes no run.

## Read by nobody yet

```yaml
threads:
  own: ["DefaultDispatch*", "arch_disk_io_*"]
  ignore: ["HeapTaskDaemon", "Jit thread pool"]
```

Which threads carry the application's own work, and which are the runtime's
housekeeping. Nothing consumes it today — not the CLI, not the agent — so it
records an intention and changes no run. Do not read a finding out of it, and
do not tell anyone a thread was ignored because it is listed here.

It is worth writing down anyway: `uninstrumented_cpu` reports any thread over
its bar, and separating the housekeeping from the application's own work is
currently left to whoever reads the report.

Masks rather than names, because `comm` is truncated to fifteen characters:
`DefaultDispatcher-worker-1` arrives as `DefaultDispatch` and the whole pool
comes under that single name, while digits inside the cut survive and
`arch_disk_io_*` still matches four distinct threads. See the naming
reference: `echolot guide naming`.
