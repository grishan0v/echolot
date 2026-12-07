# From a trace to a place in the code

[← Docs index](README.md) · [README](../README.md) · **English** · [Русский](ru/analysing.md)

Three commands sit between a trace you know nothing about and a finding you can
act on: `probe` tells you what is inside, `names` tells you what the detectors
will see, `domains` maps a finding back to a file. First, what the report
they work towards holds.

## What a report holds

`report.md` for you and `report.json` for the agent, in `.echolot/out/`.
The agent reads it through `echolot report`: an overview of one line per
detector, and each detector's rows one command away, ranked by the median
times the share of repeats that found them. The repeats of a set are read
side by side, each in a trace_processor of its own.
`echolot analyze --html` adds `report.html`: the same report in plain words as
a page, one file that opens from disk. `echolot hunt --show --html`
writes an investigation the same way: what the agent found, where, and what to change.
`echolot compare --html` does it for two reports: did it get better, and which checks moved.
`echolot ui` opens a page on this machine with whether everything is ready, a
button that records and analyses the app, the reports and the agent's answers.
In a project with no config yet it writes the first one, for how the app opens.
From a report it starts your own Claude Code or Codex on the checks you flag,
and shows its rounds as they come in.

A large Kotlin app's cold start, five repeats with default thresholds: twelve
detectors fired with 255 rows. `report.json` keeps them all in about 240 KB,
and the overview the agent reads first is about 3.5 KB. Fifteen cold starts
are read in about nine seconds.

### An example report

What `analyze` prints in a terminal for the demo that comes with echolot: five cold starts
of an app that does not exist, built by code.

```markdown
# Marker Report

Runs: **5**, numbers are medians across them
Traces: `coldStart_iter000`, `coldStart_iter001`, `coldStart_iter002`, `coldStart_iter003`, `coldStart_iter004`
Scenario: `coldStart`
Process: `com.example.app` (pid 12903 in `coldStart_iter000`, the first of 5)
Scenario window: **1136.05 ms** (from 1084.25 to 1214.18 across repeats)
Timeline: [the scenario window, 1084.2 ms, in `coldStart_iter000`](https://ui.perfetto.dev/#!/?visStart=10100000000&visEnd=11184250000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D). Each link opens Perfetto UI on the moment: open the trace it names there (Open trace file, or drop it on the page) and the view goes to it. On the report's page in `echolot ui` one click opens it with its trace.
Main thread: 40% on a CPU · 1% waiting for a CPU · 9% blocked in the kernel · 5% asleep inside a message · 43% idle at the message queue
Idle at the message queue: **450.0 ms**, from 541.5 ms into the window, after `Choreographer#doFrame #`, until `Choreographer#doFrame #` — the trace does not say what woke it (5/5 runs)
Covered by the findings below: **42%** of the main thread's window, each moment counted once
Startup: cold, **1174 ms** from the launch to the first frame: 42% sleeping · 17% `choreographer_do_frame` · 17% `inflate` · 6% blocked in the kernel · 5% `monitor_contention` · 3% `launch_delay` · 2% `bind_application` · 2% `activity_start`
That is the platform's measure rather than the window: the startup began 38 ms before the window opened, and ended with it.
Device: clock **1478 MHz** (from 1325 to 1574 across repeats), peak 54 °C, 1514 MB free at the low point
Detectors fired: **5 of 16**
> 1 detector(s) did not look, because what they read is not in this window. Their silence says nothing about the app. `composables` — Nothing in the app was composed while this recorded: its process wrote none of the sections the Compose runtime writes, so there are no composables for this check to name. An app that draws with Views has none, and the check does not apply to it.
Config: `/home/you/my-app/echolot.yml` (sha ce502af692b8) · thresholds: built-in defaults

## Markers
_the names `domains` lists and the `AGENTTMP_` ones; medians per run, self time with children subtracted_

| Marker | Runs | N | Self, ms | Total, ms | Max, ms | Threads |
|---|---|---|---|---|---|---|
| collection_load | 5/5 | 1 | 923.8 | 923.8 | 971.63 | (async) |
| collection_mapping | 5/5 | 1 | 96.0 | 118.3 | 132.5 | arch_disk_io_1 |

## Frames that missed their deadline
_the platform classifies every frame itself, and says whose fault it was. The only detector that answers "which frames stuttered" rather than "where did the total go" — and it needs no instrumentation in the app at all._

| Where | Runs | N | Total, ms | Max of any run, ms | Evidence |
|---|---|---|---|---|---|
| App Deadline Missed | 5/5 | 4 | 427.51 | 172.0 | Self Jank · 4 of 19 frames · longest 188.7 ms |

On the timeline: [the longest of `App Deadline Missed`, 188.7 ms, in `coldStart_iter003`](https://ui.perfetto.dev/#!/?visStart=10312249999&visEnd=10500949999)

<sub>detector `frame_jank`, params: {'min_frames': 3, 'min_overrun_ms': 4}</sub>

## Where the main thread spent its time
_measured as SELF time, children subtracted — otherwise one event lands in the report several times at different depths and the agent counts it twice_

| Where | Runs | N | Self, ms | Total, ms | Max of any run, ms | Evidence |
|---|---|---|---|---|---|---|
| inflate | 5/5 | 15 | 222.68 | 241.38 | 86.2 | com.example.app |
| draw | 5/5 | 7 | 120.8 | 120.8 | 38.08 | com.example.app |
| TextLayout:initLayout | 5/5 | 51 | 73.95 | 73.95 | 1.62 | com.example.app |
| Lock contention on a monitor lock (owner tid: #) | 5/5 | 9 | 61.6 | 61.6 | 25.09 | com.example.app |

On the timeline: [the longest of `inflate`, 86.2 ms, in `coldStart_iter001`](https://ui.perfetto.dev/#!/?visStart=10329310000&visEnd=10415510000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D) · [the longest of `draw`, 38.1 ms, in `coldStart_iter004`](https://ui.perfetto.dev/#!/?visStart=10299990000&visEnd=10338070000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D) · [the longest of `TextLayout:initLayout`, 1.6 ms, in `coldStart_iter004`](https://ui.perfetto.dev/#!/?visStart=10207630000&visEnd=10209250000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D)

<sub>detector `main_thread_block`, params: {'min_slice_ms': 16}</sub>

## Single occurrences far longer than the same work usually takes
_the pair to main_thread_block. That one asks where the main thread's time went in total; this one asks which single occurrence was out of line with its own history. A heavy tail hides from every sum._

| Where | Runs | N | Total, ms | Max of any run, ms | Evidence |
|---|---|---|---|---|---|
| inflate | 2/5 | 1 | 86.2 | 86.2 | median 12.1 ms of 15 · worst 7.1× |

On the timeline: [the longest of `inflate`, 86.2 ms, in `coldStart_iter001`](https://ui.perfetto.dev/#!/?visStart=10329310000&visEnd=10415510000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D)

<sub>detector `main_thread_outlier`, params: {'factor': 4, 'min_abs_ms': 40, 'min_occurrences': 5}</sub>

## Monitor contention
_ART writes a "Lock contention on ..." slice with the owner's tid — ready-made evidence_

| Where | Threads | Runs | N | Total, ms | Max of any run, ms | In the code | Evidence |
|---|---|---|---|---|---|---|---|
| main | 1 | 5/5 | 9 | 61.6 | 25.09 | owner at StoreRepository.kt:30 · blocked at StoreRepository.kt:61 | monitor contention with owner DefaultDispatcher-worker-3 (12931) at void com.example.app.data.StoreRepository.update(com.example.app.data.Item)(StoreRepository.kt:30) waiters=0 blocking from com.example.app.data.Item com.example.app.data.StoreRepository.find(long)(StoreRepository.kt:61) · owner: running 100% |

On the timeline: [the longest of `main`, 25.1 ms, in `coldStart_iter004`](https://ui.perfetto.dev/#!/?visStart=10272660000&visEnd=10297750000&startupCommands=%5B%7B%22id%22%3A%22dev.perfetto.PinTracksByRegex%22%2C%22args%22%3A%5B%22%5Ecom%5C%5C.example%5C%5C.app%2012903%24%22%5D%7D%5D)

<sub>detector `monitor_contention`, params: {'min_block_ms': 8, 'max_total_ms': 50, 'name_glob': 'Lock contention on a monitor lock*', 'name_glob_alt': 'monitor contention with owner*'}</sub>

## Blind spots: threads burning CPU with no instrumentation
_names a thread that burns CPU with no slice around it. The agent does not guess — it is handed the fact "thread T ran for 340 ms, zero slices". That is exactly where adding trace{} pays off._

| Where | Threads | Runs | N | Total, ms | Instrumented, ms | Evidence |
|---|---|---|---|---|---|---|
| DefaultDispatch | 1 | 5/5 | 0 | 522.09 | 0.0 | 100.0% of CPU outside slices |

<sub>detector `uninstrumented_cpu`, params: {'min_running_ms': 50, 'max_covered_pct': 50}</sub>

**Silent:** anr, anr_risk, app_init, binder_txn, gc_pressure, io_wait, main_thread_kernel_waits, main_thread_waits, repeated_work, runnable_starvation

<sub>trace_processor v59.1</sub>
```

## `probe` — what is inside at all

```bash
echolot probe trace.perfetto-trace --process 'com.example.*'
```

Processes, threads, the longest slices and the start candidates. This is what
fills in the config during setup: the anchor candidates it prints come from a
real trace rather than from someone's memory.

A mask that matches several processes is read as `analyze` reads it: the one
with the most slices, with a line on stderr naming the others, each by its
pid, name and slices, and when it began or ended where that was inside the
recording. A fork that still carries its
parent's name, and the lives of a process that died and was started again,
are not other processes (see
[The app's process inside the recording](#the-apps-process-inside-the-recording)). The mask
`com.example.app*` also matches a macrobenchmark's own runner,
`com.example.app.benchmark`, and its threads and slices are not the app's;
so does the app's own debug build, `com.example.app.debug`, which
`applicationIdSuffix ".debug"` installs beside the release one. So `scan`,
where a benchmark module's own package or another variant's begins with the
app's, drafts the app's process by its exact name, and keeps the mask only
where a manifest of the project declares another process of the app
(`:remote`), which only the mask reaches. Its `_evidence` says which, names
the packages the mask also reaches, and why.

The thread table is sorted by **CPU time, not slice count**. A thread with zero
slices and hundreds of milliseconds of Running is exactly the blind spot you
are looking for; sorted by slice count it would sit at the bottom.

`sliced_ms` and the longest slices read a slice the trace left open as
`analyze` does: one still open when the recording stopped runs to the end of
the trace, one its thread died inside ends where the thread died, and one
whose end was lost ends where the next of its kind began. A process killed in
the middle of a frame shows the frame cut off at the kill, not a frame as long
as the rest of the recording.

The process table counts `async` apart from `slices`, and the anchor
candidates carry `(async)` where a thread name would be. Those are the
process's own `Trace.beginAsyncSection` spans, on a track of their own and on
no thread — usually the app's hand-written markers, and almost always the
macrobenchmark's end marker. An anchor may name one. A detector never sees
one, and an agent reading the `slices` column alone would have reported an
app with two dozen named markers as uninstrumented.

An anchor candidate is written the way an anchor takes it, ready to paste.
A name with a number that differs in every recording, a frame's vsync id, a
tid or an object's identity hash, has `*` in its place,
`Choreographer#doFrame *`, `draw-VRI[[]MainActivity]@*`, and is a GLOB. A name
with no such number is written as the trace has it, and matches as written:
every name echolot reads from the config — an anchor, a `domains` entry, a
detector's mask — matches the slice of that very name, and the slices it
matches as a GLOB besides. So a renderer's `[render] DrawFrame` is written as
it is. Where a name is a GLOB, a `[`, `*` or `?` of its own is escaped, since
in a GLOB `[render]` is one letter: `[[]render] Frame *`.

**Start candidates** come after the longest slices: the sections Android writes
itself when a journey begins, the ones a journey driven by a command starts
with. A tap reaches the window as `deliverInputEvent`, an intent reaches a
running activity as `activityNewIntent`, a new screen is `activityPause`,
`activityStart` and `activityResume`, a rotation `activityRestart`, a cold
start `bindApplication`. Each is a few milliseconds long, and none reaches a
list of the longest slices in a recording that holds seconds of other work.

```
| start              | event                                | thread  | first_at_ms | n |
|--------------------|--------------------------------------|---------|-------------|---|
| deliverInputEvent* | input reached a window: a tap, a key | (async) | 650.0       | 4 |
| activityPause      | the activity in front paused, …      | main    | 730.0       | 1 |
| activityStart      | an activity was created              | main    | 745.0       | 1 |

Without a `start:`, the window opens at the process's first slice, at 40.0 ms.
```

The first column is what `scenario.start` takes: an input event's name carries
the event's own numbers, so it is offered as `deliverInputEvent*`. `first_at_ms`
is where `analyze` would open the window with it, from the start of the trace:
the first slice of the process, a thread's or an async section, that the name
matches — Android writes each input event twice, an async span first, and that
is why the tap's thread reads `(async)`. The rows are in that order, earliest
first, and the earliest is usually where the journey began. They are the
process's own: a macrobenchmark runner's `bindApplication` is not listed. A
fragment or a navigation library writes nothing of the kind, and its journey
starts at the tap or the intent that led to it. A process with none of them
says so; they need the `am` and `view` atrace categories, which `collect`
records.

It is also the cheapest check that a pulled or downloaded file is a whole
trace. A file with no trace data in it — an empty file, a `report.json` — is
refused, exit 2, as `analyze` refuses it. A recording that lost its tail (a
pull that was interrupted, a full disk, a download that stopped early) is
listed with a warning first: trace_processor reads the packets before the cut
and drops the rest without a word, and the end of a launch recording is where
the process list and the last frames are. `names` warns the same way;
`analyze` and `calibrate` refuse such a file by name. Pull or copy it again.

## `names` — how ART names things here

Most detectors are structural: duration, thread, scheduler state, or a fact
the platform recorded itself. They do not care what anything is called. But `gc_pressure`,
`monitor_contention` and `binder_txn` search by **name**, and the names are
invented by ART, differing across Android versions and vendors. You cannot
guess them — you can look:

```bash
echolot names trace.perfetto-trace --process 'com.example.*'
echolot names trace.perfetto-trace          # next to echolot.yml: its process
echolot names trace.perfetto-trace --grep 'contention|AGENTTMP_'   # only those families
echolot names trace.perfetto-trace --json   # sections, families, threads, masks
```

Cells are cut to fit a terminal, and only a terminal: a pipe or an agent
gets every name whole, and `--wide` does the same on a screen. On a real
hunt the subagent grepped the table for a name the cut had taken and set
`COLUMNS=300` by hand, which never was the reason; `--grep` is the filter it
wanted, over the family name before anything is cut.

Without `--process` and without a config the process with the most slices is
taken — on a real device that is `surfaceflinger`, not the app, and the
command says so on stderr. With `echolot.yml` in the working directory
`project.process` is the default, as it is for `analyze`.

The command collapses names that differ only by numbers (`owner tid: 1234` and
`owner tid: 5678` are one phenomenon — without this, a real trace yields
thousands of rows), sorts them into sections, and shows which detector masks
land on them.

The section that matters most is **"Missed by the masks"**: everything that
looks like GC, locks or binder yet no detector will see. That is the list to
act on. A detector the config turned off (`gc_pressure: false`) sees nothing,
so the names only it would have seen are listed there too.

A section takes a name by the shapes those slices have, never by a word
inside it: `… GC` and `waitWhileAllocating…` for the collector, `Lock
contention on …` and `monitor contention with owner …` for locks, `binder
transaction`, `binder reply` and the `AIDL::` stubs for binder. A JIT
compilation, a class being initialised (`Lkotlin/collections/CollectionsKt;`)
and the agent's own markers go to "Everything else" whatever their names
hold, and a lock of the runtime's own (`Lock contention on ClassLinker
classes lock`) is listed under locks but not as missed, since no mask is
meant to see it.

Two subtleties in the output. Something excluded on purpose via `skip_glob` is
marked as excluded rather than missed — it is a decision, not a gap. And the
mask column speaks only about detectors that search by name; a dash next to
`AppStart` does not mean nobody will find it. The one place the dash is exact
is a row whose thread reads `(async)`: an async section is listed here because
an anchor may name it, and no detector reads it. Such a section goes under
"Everything else" whatever its name says, since no mask could reach it.

### Masks live in the config

```yaml
detectors:
  gc_pressure:
    name_glob: "*GC"
```

The convention is in the parameter's name: one with `name_glob` in it masks
the slice name (`name_glob_alt` is a second mask of the same kind), one with
`skip_glob` is an exclusion. `names` also reads `thread_glob` as a mask over
the thread name, although no shipped detector declares one. A mask, as an
anchor, matches the slice of its very name as well as what it matches as a
GLOB: `name_glob: "[render] DrawFrame"` is that section, brackets and all. It takes them from
the detector files and the config itself, so a new detector with masks
appears in its output without any registration.

They live in the config rather than in SQL because adapting to a device must
not require editing a query. What ART actually calls things on Android 14 is
written down in `echolot/claude/skills/echolot/references/naming.md`.

## `domains` — the slice-to-code map

```bash
echolot domains --root .
```

`domains` is the central abstraction of the config: it turns a name from the
report into a hypothesis without scanning the repository blindly, and blind
scanning is the main context eater.

It is assembled mechanically, because a slice name is a string literal that
survives minification and is found by exact search:

```yaml
domains:
  - slice: "collection_mapping"
    module: ":feature:collection"
    hint: "Mapper.kt:5 — fun mapEntities"
```

The module comes from the nearest ancestor holding a build script. `hint` is
for humans; the engine never reads it, so fix the wording when it is imprecise.

A name held in a constant reaches the map too. Most projects that name their
markers keep them in one place — `object Marks { const val LOAD
= "collection_load" }` — and call a wrapper of their own with the constant:
`AppTraces.start(LOAD)`, `traces.trace<Items>(Marks.LOAD)`.
The literal is at the declaration; the place worth naming is the call, and
that is what the map points at, with the identifier the call used so you know
what to grep for at that line:

```yaml
  - slice: "collection_load"
    module: ":domain:base"
    hint: "CollectionLoader.kt:52 — fun load, via Marks.LOAD"
```

On a real project every marker was written that way, and the map came back
empty over the whole tree.

Precision rules worth knowing:

- a bare `trace("…")` or `traceAsync("…", …)` counts only in files that
  import `androidx.tracing`, otherwise every logging function with that name
  lands in the map. A `trace` called on `log` or `logger` is a log line
  wherever it is, with a literal, a constant or a variable;
- a constant resolves only through a call whose name says `trace` (or
  `beginSection` and its kin): `TimeProfiler.start(Marks.X)` writes no
  slice. A callee that puts, sets or gets, or says metric, attribute or
  counter, is handing the trace something other than a name;
- a call that closes a section — one whose last part starts with `end`,
  `stop` or `finish`, such as `Trace.endAsyncSection(Marks.LOAD, 7)` or
  `AppTraces.stop(LOAD)` — is no site: its begin already named the slice;
- `const val` and Java's `static final String` only. A plain `val` shares
  its name with every local in the project, and a map keyed on the simple
  name would resolve them into each other. Two constants of one name
  holding different strings resolve to neither;
- `src/test`, `src/androidTest` and `src/testFixtures` hold no sites: a
  benchmark reading a marker with `TraceSectionMetric` is not the app
  writing it. Their lines still count as source;
- `build` and `generated` are not scanned — generated code is no place for
  hypotheses.

What reaches the map, then: a literal in `Trace.beginSection`,
`Trace.beginAsyncSection` or their `TraceCompat` twins, a bare `trace("…")`
or `traceAsync("…", …)` under the import above, and a constant handed to a
call whose name says `trace`. A literal is written as the string it holds:
Kotlin's `"cost \$5"` is `cost $5` in the map. A name with `[`, `*` or `?`
is written with each of them escaped, `cache[[]hit]`. `analyze` reads an
entry as the name it is and as a GLOB, so `cache[hit]` as written matches
that name too, and also `cacheh`, which the GLOB matches; escaped, it matches
itself and nothing else.

A name built at runtime cannot reach the map, and only some of those calls
are counted: `Trace.beginSection(…)`, `Trace.beginAsyncSection(…)` and their
`TraceCompat` twins, and `trace(…)` or `traceAsync(…)` under the import, with
an identifier where the literal would be and no constant to resolve it; and
a Kotlin literal with a template in it, `Trace.beginSection("load_$id")`.
Those are mentioned in the header — they are visible in the trace, and
staying quiet about them would pass a gap off as its absence. Anything else
is neither mapped nor counted, so that count is a floor: a wrapper of the
project's own by any other name, called with a literal or a variable —
`Traces.createTrace("OkHttp CALL $path")` is one.

With `-c echolot.yml`, the map is followed by the config's own `domains:`
entries that no Kotlin or Java string of the code holds, as comments, each
with what the code has that reads like it. A marker taken out of the code
stays in the map otherwise, and `analyze` lists it as absent from every
window after it. The platform's sections are left out, as for the
[anchors](collecting.md#anchors-the-code-no-longer-writes).

### When there is no instrumentation

Then the output is not an empty section but a coverage report and the modules
with the most code and none of it instrumented:

```
# Instrumentation: 0 tracing calls across 43654 lines of source.
#
# No instrumentation. There is nothing to attach findings to…
#
#   :app                           37901 lines, 583 files
#   :design-system                  4235 lines, 48 files
```

That is an honest answer to "how much do we need to instrument before this
works": the modules with the most code and none of it, by name.

`uninstrumented_cpu` works without any instrumentation anyway — it will show
which of those modules actually burns CPU. And where the first markers go —
the entry points, from the manifest and the SDK, with a source on every row
— is `echolot mark`, in [mark.md](mark.md).

## `explain` — one detector, in words

What a detector reads, what each of its thresholds means and is counted in,
the value it runs with in this project and where that value came from, and
what each column of its rows means there:

```bash
echolot explain                                # the detectors, a line each, and what the config changed
echolot explain frame_jank                     # one of them
echolot explain frame_jank --scenario scroll   # with a scenario's own thresholds
echolot explain --json                         # all of it, as fields
```

```
frame_jank — Frames that missed their deadline
…
Thresholds, as echolot.yml runs them:
  min_frames = 7 frames · from the config, default 3 frames · calibrate: top10(count) * 1.5
      late frames of one verdict in the window, Self Jank or Other Jank, all its types together, below which none of that verdict's rows is reported
  min_overrun_ms = 4 ms · default
      how far past its deadline a frame has to finish to count as late at all

Columns, a row per location:
  …
  max_ms    bends the contract: the worst frame's overrun past its deadline, not its duration, which is `longest` in detail; 0 on a Buffer Stuffing row and on a Dropped Frame row
```

The values are planned as `analyze` plans them — the default, then the
config's `detectors:`, then the scenario's own section — so what `explain`
prints is what the next run uses, and a config `analyze` would refuse is
refused here with the same reason. A name that is no detector exits 2 with
the nearest ones and the list. A terminal gets the words wrapped; a pipe gets
each on one line, to grep. The words are the detector's own, from its file
([the header](detectors.md)), so there is no second copy of them to drift.

## Detectors for code nobody traced

Five of the detectors find a problem where nobody wrote a `trace{}` call,
which makes them the ones to read first on a project with none.

`uninstrumented_cpu` does not guess — it states a fact:

> thread `DefaultDispatch` was Running for 340 ms, zero slices

Which is exactly where to add `trace{}` and record again. The name is cut
at fifteen characters by Linux rather than by echolot: every worker of that
pool reaches the trace as `DefaultDispatch`, so write thread masks with the
truncation in mind.

So a row can be a whole pool, and `threads` says how many threads it adds
up — here, and in `monitor_contention`, `runnable_starvation`, `binder_txn`
and `io_wait`, which group by thread name too; the report says so under the
table. Eight workers' 3.8 s of waiting in a 5.7 s cold start is their time
together and not the start's: contention there was 2% of the start, which
`report --window` shows. The main thread's row of `uninstrumented_cpu`,
`runnable_starvation` and `monitor_contention` is `main`. It is told apart by
its tid, the pid: its own name, the last fifteen characters of the
process's, reads as nothing in particular, and a worker that never named
itself carries it too.

A row's `total_ms` is the thread's time on a CPU outside every top-level
slice, and `covered_ms` its time inside one: the blind spot and the rest,
which add up to the thread's CPU. Rows are ranked and compared on the blind
spot. A thread other than the main one is a row only when slices cover less
than half of its CPU (`max_covered_pct`): a pool that names nine tenths of what
it does is not where the next marker goes, and the slivers between its slices
would bury the rows that are. The main thread is a row whenever its time
outside slices clears `min_running_ms`, however well the rest of it is marked.
That time is the window's own, and the first place a regression in the app's
code hides: on a large app's cold start, whose main thread named 72–80% of
its CPU in every run, a 200 ms busy loop planted on it with no section around
it grew the window by 277 ms and was in no row until the share stopped
applying to the main thread.

A recording with callstack samples ([`runner.sampling`](collecting.md#callstack-sampling))
answers the next question in the same round: what the thread ran. The row
reads the samples that fell in its blind spot — on a CPU, outside every
top-level slice — and says so at the end of its evidence:

> 100.0% of CPU outside slices · 28 stacks: GzipSink.write 54%, ReadBarrier::Mark 21% · ours: Store.save 36%, cut 29%

Before `ours:` is what ran: on each stack, the first Kotlin or Java method
with a name, counted from the top. The frames above it are passed over,
because on a phone they are mostly the runtime's: of 8,092 stacks in the blind
spots of six sampled cold starts, 47% had ART's own code on top — the
interpreter, class loading, the collector — and 21% the C library's. A stack
with no method named is counted under its first named frame, a C++ one read
back from its mangled form, and a stack with no name at all under its file,
`[boot.oat]`.

After `ours:` is the nearest frame of the project's own code on each stack,
the place that asked for the work, and the `code` column names its file:
`sampled at Store.kt:12`. A stack with nothing of the project on it is one of
two things. `none` went down to its thread's start: work nobody of ours asked
for, or asked for by handing it to a pool, whose task runs without its
caller. `cut` ended before that, in the framework's compiled code, which
comes back without names and where the unwinder stops: 69% of those stacks
ended there. What asked for the work is not in a cut stack, and the row
says so rather than guessing.

A minified build's frames come back as R8 named them, `a.b.c`, and the row
is only worth reading once `project.mapping` names the build's `mapping.txt`
([A minified build](collecting.md#a-minified-build)); the header says when the
app's methods still read as minified.

The shares are of the samples that came with a stack. `report.json` keeps
the ten largest of each list in the row's `stacks`, with their counts; the
kernel cuts a thread's name to fifteen characters, so a pool's workers share
one row and one set of samples. Which frames are the project's is decided the
way it is for an ANR, by the packages the checkout's sources declare
([ANR](anr.md#from-a-frame-to-a-file)), so a benchmark build installed under
a suffix of its own still finds its code. A config kept outside the checkout
leaves only the package to go by, and then a library the platform lists do
not name reads as the project's. When repeats are merged, the evidence comes
from the worst repeat that has stacks: one recording of six can lose every
stack. A recording without samples gets the row it always got.

Beside `stacks` a row keeps `functions`: each function's share of its stacks,
self and inclusive, in every run, which `compare` sets against the other
side's ([Inside what moved](compare.md#inside-what-moved)). So does every
blind spot under the bar, and the main thread in the whole window, under
`window.main_thread`.

`io_wait` needs none either, and it is the one that answers a question the
others cannot even ask. A thread waiting for the disk burns no CPU, holds
no lock of yours and has no slice around it: there is nothing to profile and
nothing to instrument, so a cold start can spend hundreds of milliseconds
there with every other detector silent. The kernel is the only witness, and
it says so through `sched/sched_blocked_reason`.

It names the thread and the milliseconds, not the kernel function. Turning the
blocking address into a name needs `/proc/kallsyms`, which a production build
does not let anyone read — on an SM-A515F the function came back empty for all
6683 uninterruptible sleeps in the trace while the disk flag was set on 6486
of them. The name appears on a userdebug kernel and the row is worth acting on
without it.

`main_thread_waits` needs none either. A main thread asleep has no slice that
says what it waits for, and the kernel names the thread that woke it. A row
is a thread of the app that let the main thread go from sleeps it began inside
its own work, with its digits folded, so that Room's `arch_disk_io_0` to `_3`
are one row and every coroutine worker is `DefaultDispatch`, as the kernel's
fifteen characters leave it. `detail` names the slice it waited longest in,
then what the thread that let it go was doing over those waits (#418):
`its thread: running 80%, waiting for a CPU 10%, …`. Running, the main
thread's way went through that thread's code; anything else, that thread
was held up too, and what held it up is the cause. On
a large Kotlin app it blocked inside two SDKs' initializers until the thread
loading SharedPreferences let it go, 58 ms on the median. Those traces caught
the end of a start the system had begun on its own, right after a force-stop,
and the launch that followed was warm. A sleep with no slice open is not a
wait (#926): it is the looper with nothing to do, and the thread that ended it
posted the next message. An app that shows a WebView has one of Chromium's
threads doing that hundreds of times a run, and counted as waits it ranked
first by seconds. So a launch that sits idle until its background work posts,
as a Compose app's first launch on an A51 did for 0.7 s of 2.1 s while Room
filled its database, has no row here; the budget line shows the main thread
idle at the message queue, the lines under it the longest stretches of it
and what woke it ([Idle at the message queue](#idle-at-the-message-queue)),
and `uninstrumented_cpu` the threads that worked. A lock's
wait stays with `monitor_contention`, a binder reply with `binder_txn`, and a
sleep that `RenderThread` or another process ended is left out.

`main_thread_kernel_waits` is the same reading of a different sleep: the main
thread in the kernel for something other than the disk (`D`, `io_wait = 0`),
by the thread of the app that let it out. Here `RenderThread` and binder
threads count, since whichever thread released the lock is the finding. On a
large Kotlin app's cold launch on an A51 that was ~106 ms a launch, 97% of it
ended by the app's own threads, and where they had a slice open it was work
that maps memory: native libraries loading, threads starting, the EGL
context, dex files. A test app on the same phone confirmed the mechanism:
with three threads mapping memory beside it, its main thread spent 2.3 s
there instead of 5 ms. Which kernel lock it was, the trace does not say on a
production build; on a userdebug kernel `detail` names the function.

`frame_jank` needs no instrumentation at all: SurfaceFlinger records every
frame's deadline and what it actually took, and says whose fault a miss was.
Frames it tags `Buffer Stuffing` only waited in a queue behind the frame
before: they reach the screen late and smoothly, so their row counts them
with nothing past the deadline, after every late frame. Frames dropped for
a later one were never shown: their row, `Dropped Frame`, counts them the
same way, says `never shown`, and neither it nor the plain reading calls
them late.
Android 12 and up — see [what it needs](collecting.md#what-it-needs).
It judges the frames of the app's windows, the ones the timeline holds. A
map, a game or a video a thread of the app draws into a `SurfaceView` with
Vulkan or GL has none there, and the report says so above the findings: how
many frames went to that surface, from which thread and with which call
(`QueuePresentKHR`, `eglSwapBuffers…`), and that `frame_jank` did not judge
them, silent or not.

## Your own names, measured every time

A detector shows a marker only when it clears a threshold, and a marker you
planted is one you want the number for whatever it cleared. So a report
carries a **Markers** table above the detectors' sections whenever there is
anything to put in it, and two things decide what that is:

- every name `domains[].slice` lists: the slice of that very name, and the
  ones it matches as a GLOB;
- every name that starts with `instrumentation.temp_prefix` — `AGENTTMP_`
  when the config sets none.

Thread sections and async ones both, since a project's own markers are
usually async. One row per name, with the threads it ran on and `(async)` for
a section on no thread. Self time subtracts the children, so a marker wrapping
another reads as the difference between the two. A `domains` name that no
repeat's window held is listed under the table as not in the window: the map
points at something this scenario does not run, or the name changed under it.

That makes `domains` more than a map for the reader. It is also what `analyze`
measures of the project's own vocabulary, run after run, without a threshold
in the way.

Temporary markers that are in the code and in none of the traces get a
warning at the top of the report. The code's markers are the prefixed names
on lines tagged `// echolot:mark`, in the checkout the config is in, and they
are held against every prefixed name anywhere in the traces, the window or
not. When none of them is there, the app that was recorded was built before
them. In launch and command modes `collect` records the build on the phone,
and the warning names the gradle task that builds and installs the variant
the config measures, by the rule `mark --apply` names it with and in the
same words, the arguments that sign a build `scan` reads as unsigned
included ([mark](mark.md#what-comes-next-the-build)); in gradle mode the
macrobenchmark builds the app, so the traces are older than the markers. A
marker missing beside others that are there gets no warning here: from the
traces alone it reads as code the scenario does not run. `collect` reads the
build itself before the round, and stops at a build that lacks any of them
([Collecting](collecting.md#the-build-on-the-phone)). A name the code puts
together at run time, `"AGENTTMP_load_$id"`, counts as there when a name in
the traces starts with its fixed part. `report.json` carries the names as
`markers.unbuilt`, and every prefixed name the traces hold as
`markers.in_trace`. Its `install` is what follows `./gradlew` for each build
the warning names, the one the config measures first: the task, and the four
signing arguments where the build has them. Where a device was named to
record on, `install_device` keeps it, and the warning's command starts with
`ANDROID_SERIAL=<serial>` ([mark](mark.md#what-comes-next-the-build)). A
report written by an older echolot holds the tasks alone, and reads as it
did.

The other way round gets a warning too: prefixed names the traces hold that
no string in the code makes any more. `mark --remove` took them out, or a
hand did, after the app that was recorded was built, so it has none of the
changes made to the code since. A fix is among them as often as not, and a
round compared as if it had one says the fix did nothing. Any string in the
code counts, tagged or not, in Kotlin, Java, C or C++: a marker added by hand
without the tag is in the code all the same, and so is one in the C++ body of
a JNI call, which a walk of Kotlin and Java alone called taken out over a
current build (#1009). A name put together at run time — a template, a
format, a string joined to more with `+`, a C literal the compiler joins to
the next one or to a macro — makes every name that starts with its fixed
part. A config kept where there is no Kotlin, Java, C or C++ says nothing,
since every name would read as taken out. The warning names the gradle task as the
other one does, and `report.json` carries the names as `markers.removed`.

Names that carry the temporary prefix keep their digits. `names` folds
numbers into families — `worker-2` and `worker-5` are one pool — and leaves a
prefixed name whole: `AGENTTMP_fill_v4` and `AGENTTMP_fill_v6` are two markers
somebody wrote to tell two things apart. `names` takes the prefix from the
config or falls back to `AGENTTMP_`; `compare` takes it from the config only.
The Markers table folds nothing at all. Two kinds of digits in a name are no
number either. R8's map id, `r8-map-id-<hex>`, which a minified build writes
into every frame, is one token, `r8-map-id-#`, and not sixty-four digits and
letters folded one by one. And a method of a class with the shape R8 gives a
class it renamed, `ab0.run()`, keeps its digits, which are the class's name:
`ab0` and `ab3` are two classes and two families.

## Reading a report without opening the json

`report.json` is the contract, and it is not the thing to read whole.
`echolot report` prints one view of a report already on disk and writes
nothing but its own line in `.echolot/log/runs.jsonl`. `--html` is the one
view that writes a file, the page beside the report:

```bash
echolot report                                 # what fired: one line per detector
echolot report --detector monitor_contention   # its rows by median × share of runs, five of them
echolot report -d main_thread_block --top 12   # more rows; -d repeats for several detectors
echolot report --window                        # the anchors or the launch, the main thread, the device
echolot report --markers                       # the Markers table, fifteen rows of it
echolot report -d repeated_work --json         # the same selection as json, places included
echolot report path/to/report.json --window    # another report, a round's own copy
echolot report --plain                         # the report in plain words, one line per check
echolot report --html                          # the same reading as a page, report.html
```

Without a path it reads `.echolot/out/report.json` next to the config, or
under the working directory when there is none. A config with several
scenarios keeps each one's latest report in `.echolot/out/<scenario>/`, and
`--scenario` says whose to read, the first one's without it. The latest report
is one made on the config's thresholds and window: an `analyze` with
`--defaults`, `--set` or `--range` is a look, and without `-o` it goes to
`look/` under that directory,
`.echolot/out/look/report.json`, so that it never becomes the start page's
report or the next check's "before". Its overview names that path. A detector's view cuts the
location at 60 characters and the evidence at 100; `--wide` keeps both
whole. `--json` keeps everything and cuts only the rows, and only when
`--top` says how many.

The latest report is written over by the next run; `.echolot/out/history.jsonl`
keeps a line of each. An `analyze` that writes a scenario's latest report adds
one: the scenario, the time, the echolot version and the report's medians, of
the window, the startup, the frames drawn and the frames late. A look adds
none. `echolot hunt --done` adds one with the investigation's number, its
question and its answer. Lines are only ever appended, one JSON object each,
with their keys in one order. A line that does not read is skipped and named,
and the rest are read.

A detector's rows come in one order everywhere — `report.json`, `report.md`,
the overview's top row and the views — and over a set of repeats it is not
the order of the median alone. A row's median is taken over the repeats that
found it, so a 200 ms spike in one repeat of five has a median of 200 ms and
came before 60 ms in all five; a view that shows the first five rows showed
the spikes. Rows are ranked by the median times the share of the repeats
that found them: the spike counts for 40 ms, the steady row for 60. One
trace, or a row every repeat found, is ranked by its median as before. The
view says what it cut, and how much of that one repeat alone found:

```text
_Showing 5 of 38; of the 33 left, 15 were found in one run of 5. `--top 38` for all._
```

The cut is the view's. `report.md`, which a terminal prints and the GitHub
Action puts in the job summary, and `report.json`, which `compare`, the
`--json` views and the Action read, keep every row.

### What `analyze` prints

In a terminal `analyze` prints the whole `report.md`, as it always did.
Anywhere else — a pipe, a script, an agent — it prints what `echolot report`
prints with no view named, and says so in its last line; the files are the
same either way. An agent reads what a command prints into its context: on
a large app's cold start the whole report was 35 KB, 466 lines, in every
round of a hunt, and the layer then had it read the report again with
`echolot report`. The overview keeps every warning the whole report puts
above its findings — an anchor that missed in some repeats, repeats whose
windows diverged, repeats of different processes, a window that opened
inside a wait — and its pointers name the report's path whenever
`echolot report` with no path would read another one: an `-o` elsewhere, a
config with several scenarios, a run from outside the config's directory.

```bash
echolot analyze traces/*.perfetto-trace | head        # the overview, about 35 lines
echolot analyze traces/*.perfetto-trace --full > r.md # the whole report, into a pipe too
```

The test is the one `names` makes, turned the other way: the screen gets what
fits a screen, a pipe gets what its reader acts on, and nothing either leaves
out is out of reach. `reflect` of one session follows the same rule: outside
a terminal it prints the row `--all` gives that session, and `--full` the
whole report.

To plan a comparison before collecting its next set, give a positive target
move in milliseconds:

```bash
echolot analyze traces/ --runs-for 50ms
```

After the report, `--runs-for` estimates runs **a side** for the scenario
window and each main-thread or user-visible row, using the spread the report
keeps and the same estimator as `compare`. It assumes the next runs have the
same spread and uses no comparison floor: a floor makes a move harder to
settle. This is an estimate, not a guarantee. If the target exceeds the
current resolution, it says no more runs are estimated rather than guessing a
smaller number; a target equal to the resolution cannot clear the interval.
A count past a hundred runs a side is said as more runs will not settle it,
as `compare` says it: that is no round of `collect`.
Row counts are runs in which the row was found, not necessarily all recordings.
Four runs are needed for a spread; a row found in fewer runs is said separately.
Nothing changes in the report or in the number collected.

### A set's directory

A directory named to `analyze` or `calibrate` is one set: one scenario, one sitting. A glob
over a directory reads whatever it holds, and `.echolot/traces/` holds every
scenario `collect` recorded into it, a Macrobenchmark's output directory
every test it ran and every sitting since gradle last cleaned the build:
merged by median, they make a report that looks like any other (#154). So the
names of the files decide how a directory is read:

- traces named as `collect` names them, `<scenario>_iterNNN.perfetto-trace`,
  or whose `.recording.json` names the scenario, are grouped by scenario. The
  set is the one `--scenario` names, the open investigation's under `--hunt`,
  or the config's one among them; two of the config's scenarios and neither
  named are refused, with the command that reads each.
- traces named as a Macrobenchmark names them,
  `<Class>_<method>_iterNNN_<when>.perfetto-trace`, are grouped by test, and
  the set is one test's latest sitting: see
  [A directory the benchmark wrote by itself](collecting.md#a-directory-the-benchmark-wrote-by-itself).
- any other directory is its traces: `*.perfetto-trace`, `*.pftrace` and
  `*.trace`.

Only the directory itself is read. A round `collect --hunt` and `hunt` set
aside, `.echolot/traces/<scenario>-<stamp>/`, is read by naming its directory,
and a directory with no trace of its own is refused, with the ones under it
that hold some. Where no directory directly under it holds a trace, the
refusal names the ones further down that do, up to six levels, as
`analyze benchmark/build/outputs` names each device's directory of a
Macrobenchmark; none of them is read. A trace file the set does not take, such as a probe saved
beside it, is left out. What was read and what was left out is a line on
stderr, under the report's header, in the overview a pipe is printed and on
the page, and `directories` in `report.json`:

```
> Read from `.echolot/traces`: the 5 traces of `coldStart`. Left out: the traces of `scroll` (5); the directories under it, `coldStart-20260930-1412/`: name one to read it.
```

The start page and the report page draw this line with the info icon: it says
what was read. A line the CLI marks with ⚠️, a recording left out of the set
for one of the reasons below, they draw with the warning icon.

Trace files named one by one, or by a glob, are read as they are.

### One recording, one repeat

`analyze` counts each recording once, however it was named. A path given
twice, two globs that overlap, a symlink beside its file or a set copied under
another directory name would otherwise read as more repeats than there are:
every value twice on its side, and `compare` seeing twice the agreement there
is. The same file by its resolved path, or the same bytes by size and hash, is
one recording; the first path is kept, a line on stderr and one under the
report's Traces line name the others, and `same_recording` in `report.json`
lists them. `Runs` is the number of distinct recordings.

A trace `collect` set aside as not cold, given among cold ones, is left out
the same way: `collect` stopped the app before it and found the process
running again by the start, so it holds neither the process start nor
`bindApplication`. `analyze` reads that from the account `collect` kept beside
the trace, not from the trace, names it on stderr and under the Traces line,
and lists it in `report.json` as `not_cold`. A set of such traces alone is
read as given. See [launch mode](collecting.md#launch--we-drive-it).

A launch that ended on another activity than most of the set's is left out
the same way, and named with its repeat and the activity it ended on: an app
that opens the page read last, a login or an onboarding by itself ends its
launch there, and the window runs on through that screen. `analyze` reads
where each launch ended from `collect`'s account (`am start -W`'s `Activity:`)
or, without one, from the trace's last `performCreate:` inside the window, and
lists the ones left out in `report.json` as `ended_elsewhere`. Where as many
repeats ended on two activities, the one `collect` started is read; with none
of them that one, every repeat is, `window.activities` counts them, and the
report says the medians mix two journeys. See
[A launch that ended elsewhere](collecting.md#a-launch-that-ended-elsewhere).

A repeat `collect` recorded as the first launch since the app was installed
is named and kept: such a launch ran 300–400 ms slower than the ones after it
in every round of a field run, and it is the set's outlier rather than the
device's. `analyze` reads it from the account beside the trace
(`launch.first_since_install`), names it beside the window's length with its
window against the set's median, and lists it in `report.json` as
`first_since_install`, each with its `trace`, `repeat`, `installed_at` and
`window_ms`. It stays in the medians; analyze the other traces by name to
leave it out, or record with `runner.warmup: 1`. See
[The first launch since an install](collecting.md#the-first-launch-since-an-install).

#### Repeats that started apart

A command round with `reset_policy: none` records the app as the run before
left it, and `collect` keeps what each repeat found before its recording
(`app_at_start`: `stopped`, `running` or `resumed`, with
`launch.resumed_at_start` the activity in front). A repeat that found the app
in another state than most of the set, or another activity in front, is named
and kept: the first repeat after an install or after another scenario finds
the app stopped where the rest find it in front, and its scenario measures a
cold start in place of a new intent. The report says it beside the window's
length with its window against the set's median, and `report.json` holds it as
`app_at_start`: `most`, the `state`, `activity` and number of `repeats` most of
the set found, and `apart`, each other repeat with its `trace`, `repeat`,
`state`, `activity` and `window_ms`. It stays in the medians; analyze the
other traces by name to leave it out. See
[The app as the round finds it](collecting.md#the-app-as-the-round-finds-it).

### A trace that gives no window

A trace the window cannot be taken from at all is left out of the set too:
one with no process `project.process` matches, under any window, and one with
no launch of that process under `window: launch`. One trace in fifteen of a
startup macrobenchmark's round has carried the app's process under its last
fifteen characters, as the kernel names a thread; the mask then matched no
process, or only the benchmark's own, and the whole set stopped on that trace
with exit 2 and no report (#466). `analyze` names such a trace on stderr and
under the Traces line, `Left out: … It gives no window to read: …`, with the
sentence it would have stopped on: for a trace where the mask took another
process, the process it took, and that the app's own is not in the trace under
its name. `report.json` lists it under `no_window` with that sentence, `runs`
counts the traces the medians are over, and `compare` and the report's page
say the set is smaller than what was recorded. A launch the recording stopped
in the middle of is left out the same way, under `unfinished` (see
[A window that is the launch](#a-window-that-is-the-launch)), and so is a
repeat in which the app crashed while it started, under `crashed`, with how
long its process lived (`lived_ms`).

A name longer than fifteen characters can arrive as its last fifteen alone,
the name the kernel cut: a round of thirty cold starts of
`com.example.app.beta` held three with no process but `xample.app.beta`, and
went on with 27. When the mask matches no process and exactly one carries the
last fifteen characters of the mask's name, `analyze` reads that one as the
app's, says so on stderr, and the report's `environment.process_matched` reads
`process matched by its 15-character name, xample.app.beta`; merged, with
how many of the recordings it holds for when not all. Two or more such
processes cannot be told apart by the name the kernel cut: the trace is left
out as before, with the mask to try, and the `Left out` line on stderr adds
that the mask left it out, not the recording, and that a set stops only when
half of it or more is left out. A mask of fifteen characters or fewer takes
nothing this way, nor does a file cut short.

It holds while the traces with a window are more than half of the set. One
recording that went wrong is an accident of that recording. Most of a set
going wrong is a cause the recordings share, a mask, a scenario that starts
nothing, a recording too short for the build, and a report over the few that
went through would speak for the set from its odd ones: the launches that
ended inside a short recording are its fastest. So one trace of two, or half
of any set, is refused, and so is a set where no trace gives a window, with
the first trace's own sentence, the one it gets alone. A set in which every
trace gives a window makes the report it always made.

An anchored window whose anchor did not occur in one trace is not left out.
That trace has the process, and a window cut from the process's first or last
slice: the report says in how many repeats the anchor missed (`missed`) and
that their rows are in the medians, and `compare` names them. Whether the
scenario reached its end is the scenario's to explain, k repeats of n, where a
trace with no process or no launch has nothing of the app to read.

### The app's process inside the recording

Two kinds of process the mask matches are the app's own and not other
processes it could mean.

A process named as its parent, or as its parent's main thread, is a fork that
has not run a program of its own yet. A native helper the app starts by fork
and exec carries the app's name until the exec: Crashpad forks twice, and the
middle fork lives some 60 ms under the app's exact name, then its child runs
`/data/app/…/lib/arm64/libcrashpad_handler.so`. The app's own processes are
forked by zygote and named after the app, never after their parent. So the
fork is left out, and an exact `project.process` matches the app alone with
no warning. A mask wide enough to reach the helper names it by its path.

Processes of one name and uid that lived one after the other are one process
at two times: the app's process died and was started again inside the
recording, by a crash, by the system, or by the app itself, as a browser does
when it clears its data. Every number in a report is one process's, so one
life is read, the one the scenario points at:

| the scenario | the life read | `window.restart.by` |
|---|---|---|
| `window: launch` | the one the launch started | `launch` |
| a start anchor | the one the anchor is first in | `start` |
| neither, or the anchor in no life | the one with the most slices | `slices` |

`window.restart` lists every life by its pid, with when it began and ended
from the window's start and its slices, the pid read as `measured`, and in
`beside` the app's other processes that lived across the restart. A line
above the findings says it:

```text
> ⚠️ `org.example.browser` died and was started again inside the recording: pid 26172 ended 15542 ms into the window and pid 26979 began 115 ms later. The report reads pid 26172, the life with the most slices, and what pid 26979 did is not in its numbers. A start anchor in the scenario reads the life it is first in instead. Across the restart the app ran `org.example.browser:fire` (pid 26915, from 15478 to 15748 ms into the window).
```

The startup block is the life's own launch, or none: the next life's launch
beside a report on the life before read as one process that did both. A
narrower `project.process` cannot choose another life, since the lives have
one name; a start anchor that happens in it does. A merged report says in how
many recordings the process restarted, with one of them in full.

### Runs that drift from the first to the last

A set's medians are one state of the device measured again and again — when
the runs are alike. A device that warms up, heats, fills its caches or catches
up with background work between the first run and the last makes them a slope,
and the median of a slope is no one state of it. A comparison reads the slope
as moves: three sets of 15 cold starts of one build on an SM-A515F, each split
in two, held 7 to 12 rows past the floor first half against second half, where
random halves of the same sets held 1 to 3.

So `analyze` asks of every merged set whether its runs follow their order. It
reads the rows found in every run whose median is 5 ms or more, the floor below
which `compare` calls nothing moved, and for each one how closely its values
follow the order of the runs: Spearman's ρ, made of ranks, so one slow run
weighs no more than any other. The squares of those, averaged, are the set's
score; with nothing tied to the order it averages 1 / (runs − 1). The same
score for a thousand orders of the runs drawn at random, the same order for
every row at once, says how often chance scores as high: `p`. At 5% or less
the set drifts, and the report says so above its findings, the overview too:

```text
> ⚠️ The runs drift from the first to the last: the 62 rows found in every run follow the order of the runs more closely than 15 runs in a random order would (p = 0.026). Closest: `io_wait` com.example.app · main 610.3 → 687.1 ms (ρ +0.74); … A median over them is no one state of the device, and a comparison with this set can read the drift as a move. …
```

One test for the whole set, rather than one per row or one for the window,
because neither of those saw it. Tested row by row, no row of those three sets
survived a correction for testing sixty of them; together the rows moved enough
to make the two halves differ. The window's own trend was weak in two of the
three, and gone in all three with the first two runs left out, while the halves
still differed. Rows that move together because one run was slow in all of
them move together under every order drawn too, so they count once, not sixty
times. Shuffled, forty-nine real sets of 10 to 60 runs drifted in 52 tries of
980: 5.3%, the share a test at 95% should give.

The order is the set's, the order the recordings were made in: each trace's
own clock snapshot says when it began, and `report.json` keeps it as
`recorded_at`, a list beside `traces` for a set. A set merged from several `collect` rounds names its files
`_iter000` to `_iter004` in every round, and read by name it was interleaved,
round by round, so that the test took the repeat's number for time: 15 cold
starts of three rounds drifted at p = 0.001 by name and not at all (p = 0.11)
in the order they were recorded (#848). A `.zip` of the system trace and the
app's own says when as its system trace does (see below, #1383). A set of
which some trace does not say when is read by directory, then by file name,
numbers as numbers. Fewer than
8 runs are not judged — eight are the fewest a comparison splits four against
four — and `report.json` keeps the block either way:

```json
"drift": { "runs": 15, "rows": 62, "score": 0.117, "chance": 0.071, "p": 0.026,
           "drifts": true,
           "most": [ { "detector": "io_wait", "location": "com.example.app · main", "rho": 0.74,
                       "first_ms": 610.3, "last_ms": 687.1 }, … ],
           "where": "through" }
```

`drifts` is `null` with no `p` under 8 runs or with no row to read; `most`, the
three rows that follow the order closest with the median of their first and
last third of runs, and `where`, only when it is `true`.

A set that drifts is then asked where, because the remedy differs (#1423). Its
first run is left out, then two, up to a third of the set and as long as 8
runs remain, and the rest is put to the same test with the same bar. Where the
rest no longer drifts, and does not keep going the way the runs left out stood
apart from it, those runs are a head the device was still settling in
(`"where": "head"`, `"head": 3`, and the rest's own `p` as `rest_p`), and the
report ends its warning with what to do:

```text
… Without its first 3 runs the set no longer drifts (p = 0.782 for the other 9): likely a device still settling. `runner.warmup: 3` launches the app 3 times before the next round and records none of them; the runs already recorded are read without them by naming to `analyze` the traces from `s_iter003.perfetto-trace` on.
```

[`runner.warmup`](collecting.md#the-first-launch-since-an-install) is for the
next round. For the one already on disk nothing new is needed: `analyze` reads
the traces it is named, and the set less its head is the same traces from the
one named on. Where the rest still drifts however many first runs are left
out, the drift runs from end to end (`"where": "through"`), and leaving runs
out does not cure it:

```text
… Without its first runs, up to 4, it still drifts: likely a drift from end to end, which leaving runs out does not cure. Record the two sides of a comparison by turns, a few runs each (before, after, before, …), so that both see the same drift, or hold the device to one temperature with `runner.cooldown`.
```

A set of 8 runs cannot lose one and still be judged (`"where": null`), and gets
the advice that serves either kind: the sides by turns, or `runner.cooldown`.

This is a second look at runs the first test already called drifting, and it
reads one way only: a rest that clears the bar has not been shown to drift, on
fewer runs, which is not the same as shown steady. So the words say "likely",
and `drifts` and `p` stay the set's own. Two things keep the reading from
leaning on fewer runs alone. The rest must also not keep going the way its
head stood apart from it, falling where the head stood above it: a test of
one direction, which a steady slope fails and a settled device passes. Of 40
seeded sets of 12 runs growing 2% a run, 12 read as a head without it and 2
with it. And the head is the fewest runs that clear the bar, then each run
after them that sits nearer the head than the rest: one slow run left at the
front of the rest is one run out of order, which no test of orders tells from
chance. Of 27 seeded sets of 12 whose first three runs were slow, and which
drifted, 7 read as a head of three without that and 24 with it. On a short,
noisy set a slope can still read as a head, and a run past the head may still
have been settling. The same set gives the same words every time: the orders
come from the same seed.

`compare` warns when either side drifts, with the same advice for each — see
[the comparison](compare.md#runs-that-drift).

The same question in a comparison's units, with the noise of random halves
beside it, is `analyze --noise`: see
[This scenario's own noise](compare.md#this-scenarios-own-noise).

### A set read side by side

`analyze` reads the traces of a set at once, each in a trace_processor of its
own. All the work of reading a trace happens in that process, and echolot only
waits for its answers, so one after another kept one core busy while the rest
waited. How many at once is the smallest of three numbers: the traces, the
cores, and how many trace_processors half the machine's memory holds, each
taken at twelve times the size of the largest trace (one holds its whole
trace, up to 260 MB for a cold start of 16–24 MB). `-j N` says how many instead;
`-j 1` reads them one after another, in the same process, the way it always
did.

The report is the same either way. The reports are merged in the set's order
— the order the recordings were made in, or by directory and file name,
numbers read as numbers, for a set of which some trace does not say when;
whatever order the traces were named in — however the reading finishes, and what each trace's reading printed comes
out whole and in that order: a warning about the second trace after the first
trace's lines, never in the middle of them. A trace that cannot be read ends
the run with its own error, the first one in that order, as before; the traces
still being read are stopped rather than waited for. Ctrl-C, SIGTERM and SIGHUP
end every trace_processor of the set, not only the one that happened to be
reading.

Each trace_processor builds the window's sets once — `_slice`, `_slice_win`,
`_child_sum`, `_aslice_win` and `_tstate_win` are tables, not views, and
`_slice_win` is indexed by id — so a detector reads stored rows instead of
running the join under them again. On
fifteen cold starts of a large Kotlin app, 16–24 MB each, on an 11-core
laptop with 36 GB, eleven at once:

| | one after another | side by side |
|---|---:|---:|
| views | 225.3 s | — |
| tables | 57.4 s | 8.8 s |

The table was measured while about a second of each trace was
trace_processor's start: perfetto's client asked the shell whether it
listened and, finding it not yet up, waited a second before asking again,
for a shell that listens in 30 ms. echolot starts the shell itself now and
asks every 10 ms, so one after another each trace after the first is about a
second shorter than the table says, and so is each session `doctor` opens.
Most of what is left is each detector asked twice on a set, at its thresholds
and with them open.

Each trace_processor listens on a port of its own on 127.0.0.1. echolot asks
the kernel for the port and lets it go before the shell starts, and a shell
whose port another process took in between does not stop: it listens on
[::1] alone, and the client reached whoever held 127.0.0.1 — another
session, fed this one's trace and running this one's SQL. That is how tests
run side by side on Linux, where the kernel hands a released port out again
at random, failed with `view _proc already exists`. Now a lease holds the
port from the draw until its shell listens — a lock on the port's byte of
one file in the temporary directory — and another echolot draws another
port. And before anything is sent to what answered, echolot reads its own
shell's stderr: a shell that says it could not listen on 127.0.0.1 means the
answer came from another process, and it is started again on another port.

### A trace read again

A hunt reads one set again and again: plain, then with `--defaults` or a
`--set`, with a few more repeats added, half of it for `--noise`, one repeat
alone to see what is in it. What a trace gives does not depend on the traces
beside it, so `analyze` keeps each trace's own report — its window, its
environment, each detector's rows, before the repeats are merged — in
the project's `.echolot/cache/traces/`, and a trace read again with
everything the same comes back from there without a trace_processor. The run
says how many:

```
[i] 12 of 15 traces from the cache: read before with this echolot, trace_processor and config, so no SQL ran for them. --no-cache reads them again.
```

The run log keeps the number among the run's facts, as `cached`. The report
is the one the traces give, byte for byte, but for `generated_at`; `doctor`
checks it. An entry is used while everything a trace's report is read
from is the same, and is told by content, never by name:

| What | Told by |
|---|---|
| the trace | its bytes, by SHA-256, and the account `collect` kept beside it; not its path, so a set copied under another directory is still read from the cache, and its report names the path given now |
| echolot | its version and the code of the whole package, the detectors' SQL included |
| trace_processor | the report's `toolchain` block: the pinned version, or your binary and the version it gives |
| the config | what the reading reads of it: the process, the package, the scenario's name, anchors or window and budget, the markers' prefix and `domains`; each detector's thresholds as the run resolves them from `detectors:`, the scenario's own and `--set`, and which detectors run; the build's mapping, by its contents |
| the checkout | which composables are the project's, and which packages its sources declare, for a sampled row's stacks: kept with the entry where the trace asked, and asked again before it is used |

An edit elsewhere in the config — `runner`, `instrumentation.allowed`, another
scenario — leaves the entries as they are. `--defaults` over a config's
thresholds reads with the shipped numbers, as a config without them does, and
takes those entries. A read of the config added to the code without a line in
the key fails the test suite.

An entry is a trace's whole reading, so a `--set` on one detector, or a
threshold changed, reads the trace again; that reading is kept as well, and
the next run with it takes it. What a trace's reading printed — a detector
that failed, a process mask that matched several — is kept with it and
printed again on a hit, in the set's order. An entry that is cut short, does
not parse, or names another key is read past and written again, and one is
written to a temporary file and renamed into place.

An entry is 18 to 33 KB, for a cold start and for a scroll of forty seconds
alike. The folder keeps 256 MB, some ten thousand traces, and past that the
entries used longest ago go first. Deleting the folder costs one reading of
each trace; `--no-cache` reads every trace and keeps nothing. On an
open-source app's sets, on the laptop of the table above, medians of
interleaved runs:

| | read | from the cache |
|---|---:|---:|
| 10 cold starts, 6–7 MB each | 1.4 s | 0.5 s |
| 5 scrolls of forty seconds, 106–110 MB each | 9.7 s | 0.45 s |

What is left on a hit is starting echolot, hashing the traces, merging and
writing the report. Keeping costs the first reading about 0.1 s on the ten
cold starts, for the hashes and the entries. `compare` reads reports, not
traces, and takes them as they are. `calibrate` reads each trace with its
thresholds opened up, and keeps nothing.

## When a detector could not look

A detector with no rows says it ran and nothing cleared its bar. Some are
silent for another reason: the trace does not hold what they read. `io_wait`
reads the kernel's reason for a thread's sleep, and a recording made with
`runner.environment: false` has none; `composables` reads the names an app
writes only when the recording asked for them; `frame_jank` reads a frame
timeline that phones older than Android 12 do not write. Each detector says
what it reads in its header, and `analyze` asks the trace
([the sources](detectors.md#when-the-trace-does-not-hold-what-a-detector-reads)).

Every entry of `detectors[]` in `report.json` carries two keys for it:

```json
{ "id": "io_wait", "rows": [], "error": null,
  "checked": false,
  "reason": "The recording does not carry the phone's own state, such as why a thread went to sleep, so there was nothing for this check to read." }
```

`checked` is true when the detector ran, to the end, on a trace that held what
it reads. `reason` is there only when it is false: one sentence, in plain
words, that names what is missing. A detector that failed is not checked
either, and its reason says to read its `error`. A set of repeats is checked
only when every repeat was, and the reason then says in how many recordings it
was not. A report written before the keys existed carries neither, which means
unknown, and never checked.

`report.md` says it in one line beside the one for detectors a config turned
off, grouped by what they lack, and the **Silent** line does not name them:

```
> ⚠️ 2 detector(s) could not run, because the trace does not hold what they read. Their silence says nothing about the app. `io_wait`, `main_thread_kernel_waits` — The recording does not carry the phone's own state, such as why a thread went to sleep, so there was nothing for this check to read. A recording that holds what they read lets them look; until then those checks are open.
```

One source is asked of the window and not of the recording: the start of the
app's process, its `bindApplication`, which `app_init` reads. A scroll, a tap,
a warm start, or a recording with no launch in it holds none in its window,
and `app_init` is not checked there either. Nothing is wrong with such a
recording, and no other recording of the same window would let the check
look, so that is a line of its own, without the warning sign:

```
> 1 detector(s) did not look, because what they read is not in this window. Their silence says nothing about the app. `app_init` — The window holds no start of the app's process (`bindApplication`): what this check measures runs only as the process starts, on a cold start, so there was nothing for it to read.
```

`echolot report` says `not checked` in its table where it said `silent`, and
`echolot report -d io_wait` gives the reason. The rows of such a detector are
whatever the trace gave it; none is not the answer "clean". `compare` leaves a
detector that could not run on either side out of its table, and says so (see
[Comparing](compare.md#when-two-reports-may-not-be-compared)).

## A plain reading

`echolot report --plain` reads a report for someone who has never opened a
trace: the verdict on top, one item for each check that found something, and
the rest as a count.

```
OVER THE LIMIT    The launch takes 1.9 s. You allowed 0.5 s, so it takes 3.8 times as long.

 !  The screen waits for background work
    The main thread waited 0.7 s for `arch_disk_io_#`, in all 3 launches. That is 36% of the launch.
 ~  Work nobody can name
    5 threads or pools of threads spent 1.2 s of processor time between them on work that nothing in
    the recording names. The largest part is on `arch_disk_io_0`: 0.5 s, in all 3 launches.

 ok 14 checks are fine
```

No model writes any of it, so the same report gives the same words. Each
detector carries three fixed texts in its `.sql` header, beside `@title` and
`@why`: what was checked (`@plain_title`), how it touches the app
(`@plain_why`) and what a clean result says (`@plain_clean`). What was found is
one sentence from a template per detector over its rows, in `echolot/plain.py`.
The same words are in `report.json`, so the terminal, the page and an agent
read alike (see `references/report-schema.md` for the keys). The stretch is called "the
launch" when the trace holds a startup, and "the run" otherwise.

How much attention a check needs:

| level | when |
|---|---|
| needs attention | one thing the main thread spent or lost holds at least 15% of the launch and at least 0.15 s, in every launch. A freeze the system itself recorded (`anr`) is always here |
| worth a look | the check found something else: smaller, on another thread, or not in every launch |
| a marker to move | the only rows are near misses of `repeated_work`: a marker put one level off. It is advice on where the marker sits, not a finding, and it is not offered to an agent |
| fine | the check ran and found nothing above its limit |
| not checked | it found nothing, and it could not run on these recordings (it says why), or the report is too old to say whether it could |

A check with rows reads its rows, whatever `checked` says: a set of recordings
may have lacked what the check reads in some of them, and the rest have rows
(see [When a detector could not look](#when-a-detector-could-not-look)). Only an
empty check can be "not checked", and it is "fine" only when its entry says
`checked: true`. `analyze` always writes that key, so an entry without it is from
a report written before echolot recorded it, and says so: "This report was
written before echolot recorded whether a check could run. Analyse the
recordings again to find out." `echolot report --plain` says such a reason once
for all the checks it covers.

What the numbers rest on. The 15% is a share of the launch *as it is measured
now*: after a fix has shortened the launch, a piece that did not change is a
larger share of what is left, and can move from "worth a look" to "needs
attention". Every sentence carries both the time and the share, so a steady
piece reads steady. The 0.15 s is there because every launch has a biggest
piece, and in a short one that piece is a large share: on fifteen recordings of
a healthy half-second cold start, 15% alone marked a launch red on about
half of the three-recording sets, and with the floor on none. Both numbers
come from one app.

Only time of the main thread can need attention. What other threads did is set
against the launch's length, which is a yardstick rather than a share of it: the
CPU time of five background threads can add up to two thirds of the launch while
the main thread waits for them for a third of it, and that wait is the row that
says so. A row on another thread is at most "worth a look".

A main thread that slept with no slice open was idle, and idle time is not time
it lost, in any window: it could draw and answer taps the moment either came,
and the thread that woke it only posted its next message. `main_thread_waits`
counts the sleeps it began inside a slice and no others (#926). A report
written before then added the idle ones to a row and said so in its evidence
(`idle`, or `67% idle · 33% blocked in X`); read again, such a row counts and
says only the part blocked inside a slice, and that the rest is not counted. A
journey that an end anchor closed used to count the idle part in full, and a
WebView's thread waking the idle looper read as seconds of waiting.

The verdict sets the launch against `scenario.budget_ms`: within it is green,
up to a quarter over is yellow, more is red. Its words are of the limit, "within
the limit", "a little over", "over the limit", and not the checks' words: a red
"needs attention" at the top of a list with no check that needs attention read
as a contradiction (#824). Nothing fails either way, since there is no gate. With no budget the verdict says how long the
launch takes and that no limit is set, and its level is "no time limit", in
grey: green always means that something was looked at and found fine. [`echolot ui`](ui.md#setting-a-project-up)
takes the limit in a field when it writes a project's first config.

A window that is not the scenario's is not judged. When an anchor matched
nothing, in some recordings or in all, or the end never closed before the
recording stopped, the verdict is "not checked" with or without a limit, and
says which end of the scenario was not found and that the time was not judged
("echolot could not find where the scenario ends, so it did not judge the time
against the limit of 0.5 s") instead of how long the window took: that length
is the recording's. On the start page and the report the head names the
recording and its time ("The recording — 1.9 s"), and the start page adds
"Not checked against the limit", with no ratio to it; on the report the
callouts under the head say why. Where the trace holds the platform's own
startup, the verdict gives it as the platform's number. The plain reading and
the page say what was not found before anything else ("echolot did not find
where this scenario ends (`app_marker`) in 5 of 5 recordings, so the numbers
below are about everything the app did in the recording, not about the scenario"), the shares in
the sentences are "of the recording", and `report.json` keeps that line as
`verdict.warning`.

## The report as a page

`report.md` is a table for an agent and a terminal. For a person there is
the same report as a page (and [`echolot ui`](ui.md) opens it without writing
a file):

```bash
echolot analyze coldStart_*.perfetto-trace --html   # report.html beside report.json and report.md
echolot report --html                               # the page of the last report
echolot report path/to/003.json --html              # of another one: 003.html, beside it
```

It is the plain reading laid out as tiles, for someone who has never opened a
trace. A tile says what it shows; what explains it waits under the tile's
**Details**, closed, in the page all the same. From the top:

- **The launch**: the verdict's first sentence with its time large, its level
  and the rest of the verdict; the fastest, median and slowest launch as bars;
  and how the main thread spent the window, as one bar of its states' shares
  (working, asleep or idle, waiting for a free core, held up in the system). A
  state's name and time are written inside its share only where they fit
  whole, and under 700 px in none; the key under the bar has every state with
  its time and share. Under Details: how many recordings that was measured
  on, and what the main thread is.
- **The time limit**: the limit, with the launch drawn against it, or that
  none is set. A page written to disk with no limit has no such tile: the
  verdict's chip says it.
- **Every check at once**: a square per check in its level's colour, each
  leading to the check, all of them one stop of Tab that the arrow keys move
  along; and the count of every level. Under Details: what every check says,
  the checks the config switched off, and how the colours are chosen, in a
  sentence per level.
- **A tile per check that found something**, the ones that need the reader
  first: what was checked, its figure (the first time its own sentence says a
  time) beside the name in the trace it is about and how many recordings found
  it, its largest rows as bars, three at most, and the first sentence of what
  was found. Its level is a chip at its foot. Nothing technical is in a tile.
  Where a check's rows are threads, the main thread's is "the main thread",
  not the last fifteen characters of the package the kernel names it after,
  and a name the kernel cut at fifteen characters ends in "…".
- **Details** opens a tile to the full width: the rest of what was found, why
  it matters, and the check's measurements: the detector's id and title, its
  thresholds and where they came from, and its rows as bars on a millisecond
  axis, the median as a bar and each recording as a dot. A line marks where
  the check fires for a detector whose one threshold is a floor under the
  measure drawn (`main_thread_block`'s `min_slice_ms`, say); a detector that
  fires on either of two thresholds has no single line, and its numbers are in
  the text.
- **The checks that are fine, and the ones that did not run**, one tile each:
  a row per check with its title. A reason every one of them gives is said
  once, above them. Each row opens to its clean result or the reason it could
  not run, why the check matters, and its technical line.
- **The full technical report**, a closed tile at the end: where the main
  thread was during the window, every row of every detector on one axis, and
  then `report.md` itself as HTML, line for line.

A check that found something can be flagged in its tile. The tile beside the
checks says how many are flagged and which, and **Dig deeper** there puts
together the request for an agent from them, to copy and paste into an agent
opened on the project. Once something is flagged and that tile is out of view,
a pill at the bottom of the window does the same:

```text
/echolot-hunt `coldStart` takes 1,136 ms, the median of 5 launches, and has no time limit set. Find what is behind the rows below, and where that is in the code.

The rows of the report it stands on:
- App Deadline Missed · frame_jank · 427.51 ms, 5/5 runs · Self Jank · 4 of 19 frames · longest 188.7 ms
- inflate · main_thread_block · 222.68 ms, 5/5 runs · com.example.app
- draw · main_thread_block · 120.8 ms, 5/5 runs · com.example.app
- TextLayout:initLayout · main_thread_block · 73.95 ms, 5/5 runs · com.example.app
- Lock contention on a monitor lock (owner tid: #) · main_thread_block · 61.6 ms, 5/5 runs · com.example.app

Traces: the 5 behind .echolot/out/report.json (the last report). After which change: unknown.
```

That is the demo app with "Frames that came late" and "Heavy work on the main
thread" flagged. One investigation answers one question, so the request leads
with one: how long the scenario takes, against its limit where one is set
("against a time limit of 500 ms. Find what makes it slower than the limit"),
and what to find. The warnings at the top of the report come next, in its own
words, an anchor that matched nothing first: they say how far its numbers can
be trusted. The flagged checks follow as the evidence, the first four rows of
each in the report's order, a row every recording found before a longer one
found once, and a line saying how many more it has; the agent reads the rest
from the report.

The button beside **Dig deeper** flags where to start: the checks that need
attention, or with none of those the two that found the largest thing. With
more than three flagged, the dialog says that one investigation looks at one
question and suggests flagging three at most. So of more than three that need
attention, the button flags the three that found the largest thing, and the
tip beside it says so: "Flag the 3 largest of the 4 that need attention". A
page written to disk starts nothing
itself; the same report served by `echolot ui` can start Claude Code on the
request ([Dig deeper from the page](ui.md#dig-deeper-from-the-page)).

What holds for the file:

- **One file, nothing fetched.** The styles and the script are written into
  it, the icons are inline SVG, and so is its face, Outfit: two files that
  ship with echolot, under the SIL Open Font License
  (`echolot/pages/fonts/OFL.txt`), as the Outfit project publishes them. It names no
  address, and it carries a Content-Security-Policy that refuses any and lets
  a font come from the page itself and from nowhere else, so it opens from
  disk, from a CI artefact or from an attachment.
- **The same report gives the same bytes.** No clock is read and nothing is
  numbered at random.
- **Every word about a check is the report's**: `plain`, `attention`,
  `checked` and `reason` per detector, `verdict` at the top. The page adds
  labels and works out no level of its own. A report from before those keys
  is read the way `echolot report --plain` reads it, and the file is left as
  it was.
- **Light and dark** by the system's setting, and readable on a phone: the
  tiles stack in one column.
- **With script switched off** every check and its sentences are there, and
  Details and the technical report open with the measurements, since they are
  folds. Flagging, the tile that leads to the agent and the request need
  script, and the page says so at the top.
- **It gates nothing.** A red verdict is still exit 0.

The page beside a report is always of that report. Once a `report.html`
stands in the output directory, every later `analyze` there writes it again
from the new report, with `--html` or without, and names it on stderr with the
other files. Left as it was, the page of the analysis before would read as
this one's. `analyze` removes nothing, and where there is no page it writes
none unless `--html` asks for one.

An investigation has a page of its own, with the agent's answer in the same
shape: `echolot hunt --show --html`, described under
[The answer as a page](agent-layer.md#the-answer-as-a-page).

## On the timeline

A row says how long and how often; to see it, open the trace where it
happened. `report.md` says where: the window, and under each detector's table
the longest occurrence of its first three rows, each a link to
[Perfetto UI](https://ui.perfetto.dev):

```markdown
Timeline: [the scenario window, 1084.2 ms, in `coldStart_iter000`](https://ui.perfetto.dev/#!/?visStart=10100000000&visEnd=11184250000&startupCommands=…)
On the timeline: [the longest of `inflate`, 86.2 ms, in `coldStart_iter001`](https://ui.perfetto.dev/#!/?visStart=10329310000&visEnd=10415510000&startupCommands=…)
```

The link opens the UI zoomed to the occurrence, with the thread it happened
on pinned to the top. The trace is not in the link: Perfetto UI can fetch a
trace only from a public HTTPS address, and a recording on your machine has
none. So open the trace the link names there (**Open trace file**, or drop
it on the page): the UI applies the link to the first trace it loads. In a
set the link names the repeat whose longest occurrence it is, which is where
`max_ms` comes from.

[`echolot ui`](ui.md#the-other-pages) does it in one click: on its report
page the same moments are links to a page of its own that opens Perfetto UI
with the trace already in it. It hands over a recording as it is on disk: a
Perfetto trace, one gzip'd, or a ZIP with one inside, as a macrobenchmark
writes its recordings; Perfetto UI opens each of them, as `analyze` reads
them. A file that is none of these gets no link. A `report.html` written to
disk names no address outside itself, so there the moments are words.

The numbers are in `report.json`: `at` on a row (`ts` and `dur` in the
trace's nanoseconds, `tid` and `thread`, and `run`, the repeat's place in
`traces`) and `window.main_thread_name`. A detector says where with a query
of its own, [`-- @longest`](detectors.md#where-to-look-on-the-timeline).
The links depend on nothing but the report, so a set gives the same
`report.md` every time.

The UI could also select the slice, by its `ts` and `dur`; the link does not
ask for it, because in Perfetto UI v59 the selection moves the view after the
zoom has started and the zoom is lost.

## Idle at the message queue

The budget line's `sleeping` is every moment the main thread was asleep, and
two things look alike in it: the looper with nothing to do, waiting for the
next message, and a call inside a message that blocked. The first is the app
behaving; the second may be what is slow. Where the trace says which, the
line says them apart, and the longest stretches of idle follow it:

```
Main thread: 63% on a CPU · 1% waiting for a CPU · 21% asleep inside a message · 8% idle at the message queue · 5% before the process started
Idle at the message queue: **52.9 ms** over 59.5 ms, from 181.3 ms into the window, after `Choreographer#doFrame #`, until `loadSettings` — woken by a timer: no thread woke it, its own delayed message or timeout came due (15/15 runs)
```

That is fifteen cold starts of a map app whose splash screen draws a frame
and posts the app's init with `runLater(init, 100)`. An agent reading the
code wrote down 100 ms of idle on the way to the map. The trace says 53: for
the rest of the 100 the main thread drew the splash and served the short
messages that came in between. And it says what ended the wait: no thread,
the delayed message coming due.

- **Idle** is a sleep with no slice open on the main thread, the anchor that
  spans the window aside: the rule the window's start check and `anr_risk`
  already use. `window.idle.ms` is all of it; `window.main_thread.sleeping`
  stays every sleep, as before.
- **A stretch** is idle moments of 2 ms or more, joined across the work
  between them while it stays under 8 ms, so the inset, focus and
  empty-frame messages the looper serves while it waits do not cut one wait
  into five. Every sleep inside counts, the short ones too. A stretch is kept
  from 16 ms of idle; the header shows the three longest, `echolot report
  --window` every one kept.
- **`after`** is the work before it, the last slice of 8 ms or more that
  ended before the stretch began; **`until`** is the first slice after it,
  the message the main thread woke for.
- **What woke it** comes from the wakeup that ended the stretch's last sleep:
  `a timer` when no thread sent it (the kernel raised it from an interrupt,
  or from an idle CPU): the looper's own timeout, a delayed message, a
  `postDelayed`; a thread of the app, by name; a thread of another process,
  with the process (`InputDispatcher` of `system_server`, surfaceflinger's
  vsync); or `still idle when the window closed`, a stretch the window's end
  did not wait for.

In a set, the stretches are one when the repeats agree on what ended them —
the slice the main thread woke for and what woke it — each number a median
over the repeats that had it, and `(15/15 runs)` says how many did. The
header shows the ones more than half the repeats had.

What it does not say is whether the window's end waited for that idle. On
the same app, taking the delay out brought the init 58 ms earlier and the
map no earlier: the time went to the system and to a race with another
init. The [critical path](#what-the-windows-end-waited-for) says what the
end waited on in one recording; only `compare` on two builds says what a
change moved. And the slices are its only evidence: a sleep inside a
`Runnable` no slice names reads as idle, which `uninstrumented_cpu` and
`mark` are for.

An app idle from before the recording has no state at all until its first
wake: the kernel writes one when a thread is switched or woken, and nothing
before. A scroll whose script starts a moment after the recording, or a
whole trace of an app left open, opens on that stretch:

```
Main thread: 14% on a CPU · 11% asleep inside a message · 48% idle at the message queue · 25% asleep from before the recording
```

`window.main_thread.asleep_before_ms`, from the window's start to that first
wake. It is named only when the trace says so — the thread's first state in
the whole trace is that wake, inside the window, and the trace saw neither
the thread nor its process created — and it is no hole: the warning about a
window only partly accounted for counts it as seen. A process that started
inside the window gets that warning as before.

Some phones write no wakeup of a main thread at all, even when the recording
asks for them. The thread's first state is then its first switch onto a CPU,
`Running` rather than a wait for one, and it reads the same: a thread
switched in was runnable just before, so it was there and asleep until then.
A launch window is the exception: a process forked inside it is switched in
first too, so there that stretch stays `before_process_ms`.

## What the window's end waited for

The budget says where the main thread's time went, and each detector looks
at one thread or one kind of wait. Neither says what the end of the window
waited for, and the two are not the same: on a map app's cold start a build
that started the native core 55–60 ms earlier on the main thread brought the
map's first frame no earlier, because the end was waiting on system_server
and on another init, not on the main thread. The line under the budget walks
that chain back from the end:

```
Critical path to the window's end, from the main thread: **226 of 262 ms**, 34 ms of it in other processes — the main thread 171 ms (on a CPU 143.2 · waiting for a CPU 22.9) · system_server 24 ms · `RenderThread` 13 ms · /system/bin/surfaceflinger 6 ms · /system/bin/servicemanager 3 ms · 9 ms elsewhere; the first 41 ms are before the main thread began
Waited on: **4.8 ms** on `binder:#_#` of system_server, from 75.1 ms into the window, in `AIDL::java::IActivityManager::attachApplication::server` — on a CPU 3.8 · waiting for a CPU 1.1 — while the main thread was in `binder transaction` (10/10 runs)
Waited on: **9.6 ms** on `RenderThread`, from 247.6 ms into the window, in `flush commands` — on a CPU 9.3 · waiting for a CPU 0.3 — while the main thread was in `traversal` (8/10 runs)
```

That is ten cold starts of Kiwix on an SM-F711B. The end waited on the
app's own main thread for most of the launch, 23 ms of it for a CPU; on
system_server for 24 ms, most of it inside the app's own binder calls; and
the first 41 ms on the process being made, which is the system's.

- **The walk.** From the thread that ends the window, back to its start:
  while that thread ran or waited for a CPU, it was the path; while it
  slept, the path is the thread that woke it, from the moment that one was
  last woken, and so on back. A lock's waiter is woken by the owner as it
  lets the lock go, so a `monitor contention` leads to its owner; a binder
  call to the thread that answered it, in whatever process. The walk is
  trace_processor's own (`sched.thread_executing_span`), and it needs
  `sched_waking`, which `collect` records.
- **The root** is the thread the end anchor that closed the window is a
  slice on, so a window that ends on a renderer's first present is walked
  from the renderer. A launch, and a window closed by an async section, are
  walked from the main thread.
- **Asleep, woken by no thread** on the path is a sleep the walk had nowhere
  to go from: a timer coming due, an interrupt, or a wakeup the trace kept
  no waker for. The end waited for it. A wait for the disk an interrupt
  ended is `blocked in the kernel`.
- **An interrupt that names a thread.** The kernel records an interrupt's
  wakeup as whatever thread was on that CPU. A recording in ftrace's
  compact form also keeps the kernel's flags, which say that it was an
  interrupt, and the walk stops there. `collect` asks for the compact form,
  so a phone whose tracing service writes the flags (an Android 15 phone
  with perfetto v46 did) gets the kernel's own answer for every wakeup.
  Older tracing services write the compact form without the flags: an
  Android 13 phone with perfetto v25 did. So do traces recorded before
  `collect` asked for the form, which did not keep the flags for almost
  any wakeup. On such a recording a timed `Thread.sleep` once came out as
  the launcher's work, because the timer fired while the launcher's thread
  was on the CPU. So when no wakeup in the trace is marked as an
  interrupt's, the walk guesses: a wakeup counts as an interrupt's when
  the waker is in another process, it came from the CPU the sleeper last
  ran on (where a timed sleep's timer fires), and no binder call ties the
  two. The sleep stays the sleeper's own. A real wakeup from another
  process that comes from that CPU, such as SurfaceFlinger's vsync over a
  socket, is read the same way. That guess still applies to traces
  recorded before the change, and to phones whose tracing service writes
  no flags.
- **`Waited on`** lines are the longest stretches of the path off the root
  thread, in time order: the thread, the slice it was in, its states, and
  the slice the root was waiting in, or `waited at its message queue` when
  the main thread was idle and the end waited for whoever posted its next
  message. The header shows the three longest; `echolot report --window`
  every one kept, with every thread and process the path crossed.
- **No line** when the window has no end to walk back from — the whole
  trace, or an end anchor that matched nothing — and when the trace has no
  wakeups: without them the walk is the root thread alone, and it would read
  as if nothing else had held it.

In a set, each thread's time is the median over the repeats, a thread a
repeat's path did not cross counted as zero there. A stretch is one across
repeats when they agree on its thread (another process's by the process
alone, since system_server answers from whichever binder thread is free),
the slice it was in and the slice the root waited in. The header shows the
ones more than half the repeats had.

## Where a cold start went

The header's budget says where the window went by thread state. When the
trace holds a launch of the app, a line under it says where the launch went,
by Perfetto's own account:

```
Startup: cold, 1359 ms from the launch to the first frame: 42% `bind_application` · 13% `monitor_contention` · 12% `choreographer_do_frame` · 7% `binder` · …
That is the platform's measure rather than the window: the startup began 121 ms before the window opened, and ended 4039 ms before it closed.
```

The standard library finds the launch (`android_startups`) and gives every
moment of it to one reason (`android_startup_opinionated_breakdown`): the
platform's sections on the main thread, `binder`, the lock waits, `io`, the
thread states for what no section covers, and `launch_delay` for the time
before the app's main thread ran at all. On six cold starts of a large Kotlin
app on an SM-A515F it found the launch every time and accounted for all of
it. The reasons go into `report.json` as `window.startup`, in milliseconds,
merged across repeats by the median of each.

The launch is the platform's measure, from the intent to the first frame. The
window is the config's. They rarely coincide: a window opened at
`bindApplication` misses the process starting, and one with no end anchor
runs on for seconds after the first frame, as it did above. The second line
says how far apart they are, and warns when they do not overlap at all. For a
cold-start question, the launch's reasons are the account of the time the
user waited.

## A window that is the launch

A scenario can take the launch as its window and name no anchor at all:

```yaml
scenario:
  name: coldStart
  window: launch
```

The window then starts at the intent, as the platform records it, and ends
at the later of the launch's end and the end of the app's first
`reportFullyDrawn()` call. The report says in its header which the trace
gave:

```
Scenario window: **696.31 ms**
Window: the launch as the platform records it, from the intent to the end of the app's `reportFullyDrawn` call, which came after the first frame.
Main thread: 61% on a CPU · 6% waiting for a CPU · 3% blocked in the kernel · 20% sleeping · 10% before the process started
Startup: cold, **617 ms** from the launch to the first frame: …
That is the platform's measure rather than the window: the startup began with the window, and ended 79 ms before it closed.
```

An app that does not call `reportFullyDrawn()` gets `from the intent to the
launch's end, its first frame`, and `report.json` says `window.defined_by:
"launch"` where the first says `"launch+reportFullyDrawn"`. When the app's own
slice of the call is not in the trace, system_server's record of the same
call closes the window, and the line says so.

`defined_by` names the rule the window was cut by, not which of its two
moments came later. An app that calls `reportFullyDrawn()` once its content
has loaded races its own first frame: on one app the call came 1.3 ms before
that frame in one repeat of five, and a build that delayed the first frame by
300 ms made the call before it in four of five. Such a repeat is still
`launch+reportFullyDrawn`: its window closes at the launch's end, the later
of the two, and `window.before_first_frame` is `true`. A set counts those
repeats in `window.before_first_frame_runs` (`"1/5"`), and its line says so:

```
Window: the launch as the platform records it, from the intent to the end of the app's `reportFullyDrawn` call, or the launch's end, its first frame where that came later: the call came before the first frame in 1 of 5 repeats. Which came first is the app's own race, and one window either way.
```

A set where the app called it in some repeats and never in others measured
two windows, and is warned about (see [Two windows](compare.md#two-windows)).

The line this `analyze` leaves in the run log, `.echolot/log/runs.jsonl`,
keeps the same value among its facts, as `window_defined_by`. The report is
overwritten by the next `analyze` and the log is not, so a launch run can
still be told later from an anchored one, whose line counts its two anchors
and has no such key.

A launch ends when the first frame is drawn. That is the whole wait for an
app that holds its splash screen until its content is ready. An app that
draws a placeholder first is still loading after that frame, and only its
`reportFullyDrawn()` call says when it is done: without the call, the work
after the first frame is outside the window, and the report says how much of
it there was (see [What the app drew after the window](#what-the-app-drew-after-the-window)).

### A start the app hands over

A splash activity that draws a frame and then starts the app's main activity
by itself is one start for the user and two launches for the platform: the
second one is recorded as `launchingActivity#<id>:completed-same-process`,
from the app's own call to the main activity's first frame. The window runs
on through it, and through any launch after it of the same kind:

- the launch is the same app's, and begins after the one before it ended;
- nothing was delivered to the app between the two (no `deliverInputEvent`),
  so it is not a tap that opened a screen;
- the activity the launch before ended on is destroyed once the next launch
  is under way: a splash, a trampoline or a gate leaves, while an activity
  the app opens over its main screen keeps the main screen beneath it, and
  is not followed.

The window then closes at the end of the last such launch, or on
`reportFullyDrawn()` when that comes later, and `window.defined_by` is
`launch+handover`. The line says where the first frame was:

```
Scenario window: **690.23 ms** (from 666.95 to 719.33 across repeats)
Window: the launch as the platform records it, from the intent to the end of the launch the app handed its start over to, that launch's first frame. The trace holds no `reportFullyDrawn` call after the launch began. `org.example.SplashActivity` drew the launch's first frame at 181 ms. 263 ms later, with nothing touched, the app went on by itself to `org.example.MainActivity` and finished the one before: the start was not over at that frame, so the window runs on. The launch ended on `org.example.MainActivity`.
```

`window.handover` in `report.json` holds the same: `from` and `to`, the
first frame from the window's start (`first_frame_ms`), the time from it to
the app's call (`after_ms`), how many launches were followed, and, merged,
in how many repeats (`runs`). The startup line under it is still the first
launch, the platform's own measure. On an open-source app whose splash
starts its native core on the main thread, the window used to close at the
splash's first frame, 181 ms of the 690 the user waited for the map, and
the 181 ms of native start after that frame was outside it.

A platform launch already runs on through an activity the app starts before
its first frame, so the window is the same whichever side of the splash's
frame the app hands over on. A set where the app handed over in some repeats
and not in others measured two starts: the header says so and `compare`
refuses it, as it refuses a `launch+handover` report against a `launch` one.

A window cut by anchors does not run on: it ends where its end anchor does.
When that anchor is a frame (`Choreographer#doFrame*`, `DrawFrame*`,
`traversal`) and the frame it closed on was drawn by an activity the app
then left the same way, after an `activityStart` inside the window, with
the main thread's next `activityStart` after it, nothing delivered to the
app between the two and the first activity destroyed once the next was
under way, the report warns above its findings that the window is the
screen that handed over and not the one after it. `window.end_anchor.trampoline`
holds `from` and `to`, where the window closed (`frame_ms`) and where the
next activity began (`next_ms`), both from the window's start, and, merged,
in how many repeats (`runs`). The rule reads the main thread alone, so it
holds on a phone that leaves no launch for `window: launch`, and before
Android 12, where the trace names no class, it says "a frame" and "another
activity".

The line ends with the activity the launch ended on, ``The launch ended on
`org.example.MainActivity`.``, where the trace names it: Android 12 and on
write a `performCreate:<class>` slice for every activity created, and the
last one inside the window is it (`window.activity` in `report.json`). A
launcher that is an `<activity-alias>` is created under the alias's name,
and `am start -W` names the activity behind it; with `collect`'s record
beside the trace, the line names both, `` `org.example.Launcher` (an alias
of `org.example.SplashActivity`) `` (`window.alias`).

Above the findings, the report names the app's `BOOT_COMPLETED` receiver when
the main thread ran it inside the window, with its time over the repeats
(`window.boot_receivers`): on Android 15 every start after a force-stop runs
it, and a user's start does not. See
[Android 15: what a force-stop adds to a cold start](collecting.md#android-15-what-a-force-stop-adds-to-a-cold-start).
The line is said of any window that holds the receiver, an anchored one cut
from `bindApplication` too.

Such a window opens before the app's process exists, so the main thread has
no state for its first stretch: `10% before the process started` above. That
is the launch's own time, named in the budget, and the warning about a
window only partly accounted for does not fire on it.

The [plain reading](#a-plain-reading) calls this window the launch. Its
shares are of the window's length, with the stretch before the process
started and whatever follows the first frame in it, and its verdict holds
that length against `scenario.budget_ms`. The launch window is longer than a
window cut from `bindApplication` to the same call, by about 0.14 s on the
launches this was measured on. So a limit chosen for an anchored window is a
limit for a shorter stretch, and a share read under one window is a point or
two lower under the other for the same milliseconds.

`analyze` refuses a trace that holds no launch of the process: the app has to
be started inside the recording, as `launch` mode and a startup
macrobenchmark do. In a set, it leaves such a trace out and names it, while
the traces with a launch are more than half of the set (see
[A trace that gives no window](#a-trace-that-gives-no-window)). A trace
`collect` recorded in `launch` mode is not sent to that mode again: when the
trace's launch is the permission controller's, the
refusal says a permission dialog took it and names the command that grants
the permission (see
[A permission dialog over the launch](collecting.md#a-permission-dialog-over-the-launch)),
and otherwise it says `collect` started the app and the platform recorded no
launch of it. It sends the reader to `echolot probe` on the trace only where
the trace stays: `collect`'s look at the first repeat of a round of more than
one stops the round, and that trace goes with it.

A launch is the app's by its package, read up to the first colon. Android 11
on a Xiaomi phone with MIUI 13 names its launch `launching:
<package>:<time it began>`, and Perfetto's startup table took the time as part
of the package and tied the launch to no process: every such trace read as
holding another app's launch, named with its time, and `window: launch`
stopped every round `collect` started (#1409). No Android package name holds a
colon, so the part before it is the package. Such a launch gives its window,
and is tied to the app's process the way the library ties the rest, by the
package and a main thread that resumed an activity inside the launch: the
startup line has its type and its reasons, and in a process that was started
again the life the launch started is the one read. A launch named without the
time reads as it did.

An app that crashes while it starts leaves no launch either: the platform
cancels it, and the trace's next launch is often the system's dialog saying
the app stopped. A release build that threw in `Application.onCreate` was
said as "no launch of the app; the launches it holds are of" that dialog's
package, and the crash was not named (#1123). When the app's process started
inside the recording and ended before its first frame, while the platform's
launch of it was under way, `analyze` says the app crashed while it started:
when its process started and how long it lived, and the outermost slice its
main thread still had open, such as `bindApplication`, where the app's
`Application` and its content providers are created. The trace holds no
exception, exit code or signal: `adb logcat -b crash` on the phone has the
stack. In a set such a repeat is left out under `crashed`, and `probe` says
the same under the process's threads. A process that ended with no launch of
the app under way is not called a crash, and `probe` says only when it
started and ended.

A start can fail before the app runs at all: `am start -W` inside the
recording, and the platform ends its `launchingActivity#<id>` a few
milliseconds after the intent with `launchingActivity#<id>:failed`, while no
process of the app ever starts. Such a trace was told that no process matched
and to try a mask of the name's last fifteen characters, which cannot find a
process that never ran (#1157). `analyze` now says the platform's start failed,
how long after the intent, and that the trace holds nothing of the app; the
trace does not say why, the output of `am start -W` and `adb logcat` do. Under
`window: launch` and an anchored window alike, and in a set's `Left out` line.
A process that carries the name's last fifteen characters is the app's under a
cut name: alone, it is read as the app's (see
[A trace that gives no window](#a-trace-that-gives-no-window)), and two or more
keep the advice about the mask.

A launch the recording stopped in the middle of is in the trace with no end,
and Perfetto's startup table leaves it out: a debug build of a large app that
cold-starts in about 11 s, recorded with the default `runner.duration_ms` of
12,000, used to read as holding no launch, and one such repeat failed the whole
set (#921). `analyze` says the launch had not ended, with where it began in the
recording and how long the recording was, leaves that repeat out of the set and
names it in the header, and refuses a set whose launches that ended are not
more than half of it (see [A trace that gives no window](#a-trace-that-gives-no-window)).
`collect` says it under the repeat when `am start -W` took longer than the
recording had left after the intent. Raise `runner.duration_ms` for such an
app. The detectors read this window as they read any other.
Reports of two launch windows that closed differently are not compared; see
[compare](compare.md#two-windows).

It costs time only on a trace that has a launch to break down: the breakdown's
tables are computed when the module is included, which took 0.8 s on each of
those starts.

Under the device line the header says how ART had compiled the app, and what
it compiled and verified while the window ran:

```
Compiled: **speed-profile** (install-dm) · JIT 7 methods, 97 ms · 9 classes verified at run time, 68 ms, 5 ms of it on the main thread
```

It is read from ART's own slice for the app's dex, so it holds for whatever
build was on the device, whichever way it got there. `speed-profile` is the
app compiled from a profile, which is how an install from Google Play usually
arrives. `verify` and `run-from-apk` compiled none of it ahead of time, and
the header warns: the interpreter and the JIT carried the launch, and its
numbers are slower than what most users see. On the SM-A515F a large app's
launch took ~1.4 s on its benchmark build and ~8.8 s on a debuggable build of
it that nothing had compiled. `compare` warns when two rounds differ in it.

A debuggable build is said before that line, and its filter is not blamed:
ART runs a debuggable app interpreted and with the JIT alone whatever its
profile, so the advice to record a build compiled from its baseline profile
cannot help it (#925). The trace says so when it recorded the package list
(`android.packages_list`, which a Macrobenchmark's config holds); otherwise
`collect` reads the package's flags once a round, in the same call that reads
the device's settings, and keeps `debuggable` beside each trace.
`environment.debuggable` is `true` or `false` for one recording, and
`{"repeats": k, "of": n}` for a set, n counting the repeats that said.

`environment.emulator` is `true` where `collect` recorded on an emulator,
for a set where any repeat was, and `false` where every repeat was on a
phone; it is absent where a trace does not say. A report recorded on an
emulator says so above its device line, and so does its page: its timings
are the host's ([An emulator](collecting.md#an-emulator)).

### What the app drew after the window

A launch closed on its first frame says nothing of what the app drew next.
An app whose first frame is a placeholder, a reader whose article comes in a
`WebView`, a feed that fills in from the network, has its content after the
window. The report measures that stretch and says it under the window's
line. On Kiwix with a book open, 15 cold starts on Android 15, the article
showed in a WebView about 400 ms after the intent, after a window of 236 ms:

```
Window: the launch as the platform records it, from the intent to the launch's end, its first frame. The trace holds no `reportFullyDrawn` call after the launch began. The launch ended on `org.kiwix.kiwixmobile.main.KiwixMainActivity`.
After the window: the app drew **41 more frames over 582.01 ms** (from 559.38 to 729.96 across repeats), its main thread on a CPU for 241.51 ms of them, before it went quiet. A `WebView` first drew 397 ms after the intent. If the screen was not ready at the first frame, the window is shorter than the wait: the app's `reportFullyDrawn()`, called once its content is there, closes the window on that call; or `start: bindApplication` and `end: WebViewFunctor::drawGl` in place of `window: launch`, a window from the app's start, not the intent, to that draw.
```

How the stretch is measured, kept in `report.json` as `window.after`:

- It starts at the window's end and runs to the end of the last frame the
  app drew before its main thread sat idle for 200 ms with no frame begun. A
  frame is the main thread's `Choreographer#doFrame` or the RenderThread's
  `DrawFrame`. Idle is asleep with no slice open on the main thread, as
  `window.idle` reads it: a main thread on a CPU, waiting for one, in the
  kernel or inside a slice of its own is busy, so a WebView's engine that
  starts between two frames carries the stretch on.
- It stops earlier at the first input to the app, a person's doing and not
  the start's, at the next launch, or at the recording's end. `until` says
  which: `quiet`, `input`, `launch` or `trace`, and the line says it too.
- `frames` is the main thread's frames in it, `ms` its length and
  `main_cpu_ms` the main thread's time on a CPU in it.
- `content` lists the views that drew for the first time in it: a `WebView`
  (`WebViewFunctor::drawGl` or `drawVk` on the RenderThread), or a surface of
  the app's other than its windows', which a `SurfaceView` that shows a map,
  a video or a game draws on. Each has its first draw from the intent
  (`first_ms`) and the end anchor that matches it (`end`).
- The line is said when the main thread's time in the stretch reaches
  100 ms (`material`), a tenth of a second a person notices. Wikipedia's
  cold start, whose first frame is its feed, drew 20 more frames over 180 ms
  with 48 ms of its main thread, and the report is quiet about it. Kiwix
  with no book open is said: its first frame shows "no open books", then
  the app starts the WebView's engine and draws an empty WebView, 14 frames
  over 452 ms with 138 ms of the main thread. Whether the screen was ready at
  the first frame is for a person to say, so the advice opens with "if".
  `echolot report --window` gives the stretch whatever its size.
- The page says it after the launch's length, and `collect` after its first
  repeat. Where the stretch was measured in some launches of the set only,
  the page says in how many.

Nothing about the window changes: its bounds, its rows and what `compare`
holds against are as they were. `window.after` is measured for a launch
closed at its end or at the end of a hand-over, and not for one closed on
`reportFullyDrawn()`, where the app said when it was done. A merged report
has the medians, the shortest and longest stretch (`ms_min`, `ms_max`), the
`until` most repeats had, `runs`, and the views at least half the repeats
saw, each with its own `runs`.

Two things read as quiet that are not: a screen that waits for its content
with nothing moving on it while a thread of its own loads it, and a main
thread asleep inside code nobody instrumented, which `window.idle` cannot
tell from the looper's idle either.

To end the window on the content, there are three ways, each with a price:

| | what to do | the window then | the price |
|---|---|---|---|
| `reportFullyDrawn()` | the app calls it once its content is on the screen: `Activity.reportFullyDrawn()`, or in Compose `ReportDrawnWhen { … }` or `ReportDrawnAfter { … }` from `androidx.activity:activity-compose`. For a WebView's page, from `WebViewClient.onPageCommitVisible` or a `WebView.postVisualStateCallback` | from the intent to the end of the call, `launch+reportFullyDrawn` | a change to the app, and the app decides what drawn means: a call made too early closes the window too early, and one before the first frame closes nothing. The start stays at the intent. Macrobenchmark's `StartupTimingMetric` reports the same call as `timeToFullDisplayMs` |
| anchors | `start: bindApplication` and `end:` the slice the line names, or another `echolot probe` lists, in place of `window: launch` | from the app's `bindApplication` to the end of the first `end` slice after it | no change to the app, but the window opens at the app's first slice and not at the intent: on Kiwix 78 ms later, with the process's own start outside it. A view's first draw is not always its content: a WebView can draw an empty page first |
| a marker of the app's own | `Trace.beginSection` or `androidx.tracing`'s `trace("…") { }` where the content is shown, named as `end` | as with anchors | a change to the app, and still the `bindApplication` start: for a launch, `reportFullyDrawn()` is the better change |

Each defines the window differently, and `compare` refuses a report of the
old window against one of the new (see [Two windows](compare.md#two-windows)):
record both sides again.

## The whole trace as the window

A recording made outside the config's scenarios — a scroll recorded by hand,
a teammate's trace, a `.pftrace` from Android Studio — has none of the
scenario's anchors in it. Measured as the scenario, its anchors miss, the
window falls back to everything the process did, and the report opens with a
warning that its numbers are not about the scenario, under the scenario's
name. `--whole-trace` measures it as what it is:

```bash
echolot analyze scroll.perfetto-trace --whole-trace
```

The window is the trace, from its first moment to its last; no anchor is
looked for, so none can miss. The report's scenario is `whole-trace`, it
runs on the config's top-level thresholds, and it goes to
`.echolot/out/whole-trace`, where no scenario's latest report is:

```
Scenario: `whole-trace`
Process: `com.example.app` (pid 4100)
Window: **400.0 ms**
The window is the whole trace, from its first moment to its last: no scenario cut it, so every number below is about everything the app did while the recording ran.
```

`report.json` says `window.defined_by: "whole"`, and the run log keeps it as
`window_defined_by`. This is the one window a report calls the whole trace:
one whose anchors matched nothing runs over the process's own first and last
slices, and says so. A scenario the config names for such recordings can ask
for the same window with `window: whole` in place of `start` and `end`; it
keeps its own name and thresholds, and takes no `budget_ms`, since the
recording is as long as somebody let it run. `--whole-trace` beside
`--scenario` is refused: the two are two answers to where the window is.

The plain reading calls such a window the recording and holds it against no
limit. A launch inside the trace is still described in the header, as the
platform's measure set against the window. Where the trace holds no start of
the app's process, `app_init` says it did not look (see
[When a detector could not look](#when-a-detector-could-not-look)). `compare`
refuses a whole-trace report against one of a scenario's window, and says how
to make the two alike: both with `--whole-trace`, or both without (see
[compare](compare.md#two-windows)).

## A stretch of one trace as the window

A stretch spotted in Perfetto — a spike, a run of late frames, an idle gap —
is measured with `--range`, without writing anchors into the config:

```bash
echolot analyze scroll.perfetto-trace --range 184239100000000..184239900000000
echolot analyze scroll.perfetto-trace --range 500ms..900ms
```

The bounds are either raw trace timestamps in nanoseconds, as Perfetto shows
them, or offsets in milliseconds from the trace's first moment, written with
`ms`, which is where Perfetto's timeline starts at zero. The syntax says
which, and both bounds are written the same way. The window is exactly that
stretch; no anchor is looked for. The scenario's process and thresholds are
the ones it is read with (`--scenario` picks another's), and its `budget_ms`
is not set against it: a range is as long as whoever typed it made it. The
header prints the range both ways:

```
Window: **400.0 ms**
The window is the range given with `--range 500ms..900ms`: 10500000000 to 10900000000 ns in the trace's clock, 500.0 to 900.0 ms from the trace's start, read with the scenario's process and thresholds.
```

`report.json` says `window.defined_by: "range"`, with `window.range` holding
the bounds both ways (`start_ns`, `end_ns`, `start_ms`, `end_ms`) and as they
were typed (`asked`). The critical path is walked back from the range's end,
from the main thread. A range is a look: without `-o` the report goes to
`look/` beside the scenario's latest report, never over it, and inside an
investigation it is filed as a look, not a round. The range is part of what
the cache keys a trace's reading by.

Refused before the trace is opened: a range whose end is not after its
start, bounds of two forms, `--range` beside `--whole-trace`, and more than
one trace, since a raw timestamp of one recording is no moment of another. A
range not all inside the trace is refused as soon as the trace's bounds are
read, before any detector runs, with where the trace runs. `compare` refuses
a range against any other window (see [compare](compare.md#two-windows)).

## What the device was set to do

Two settings of Developer options change what a repeat measures, and the
trace carries neither, so `collect` reads them once a round and keeps them
beside each trace (see [collecting](collecting.md)). The
header says them only when they are not as a phone comes:

```
Animation scales: all three `5`, where a phone comes with 1: an animation lasts its length times its scale, and the frames that draw it, with the work behind them, change with it. Developer options set them back.
> ⚠️ "Don't keep activities" was on: the system destroyed each activity as soon as it left the screen, so a return to the app created it again, a warm start where a phone without it starts hot. Switch it off in Developer options: `settings put` changes the setting and not the running system.
```

At 0 the scales turn animations off, and the line says that the work of
drawing them is not in the numbers; a scale of 0 is how UI tests run, and it
is said rather than refused. "Don't keep activities" is a warning where the
scenario returns to a living process, as a `reset_policy: none` round or a
command scenario does; for cold starts recorded with a force-stop it is a
plain line, since a cold start creates its activity anyway. A set whose
repeats split on either says in how many of them. A report of traces
recorded before `collect` read these says nothing about them, which is not
the same as a phone as it comes, and `compare` says so.

## From a row to a line, without `domains`

Some rows name the code themselves. ART's contention slice carries both
sides of the lock as frames — `at void pkg.StoreRepository.update(…)(StoreRepository.kt:30)
waiters=0 blocking from … StoreRepository.find()(StoreRepository.kt:61)` — and
`main_thread_block` names a class when the slice is a View being inflated.
When ART did not know the owner's method it leaves out ` at <frame>`, about
one contention slice in fifty on real cold starts, and the waiter's side is
placed alone.
A blind spot with samples behind it names the project's method the samples
fell under most. `analyze` looks those up in the checkout the config sits in
and writes the answer into the row: a `code` column in the markdown, and
`places` in the json with the symbol, the file relative to the project, the
line and which it is (`owner`, `blocked`, the `location` itself, or
`sampled`).

A minified build writes the lock's frames as R8 named them,
`a.a.run()(SourceFile:6)`, and no file of the checkout holds them. With
`project.mapping` set, `analyze` names both back before it places them: the
place is the method the runtime stood in, inlined into another or not, at the
line it came from, and it carries `retraced: true`. The table shows the
evidence by the names given back; `report.json` keeps the frame as it was
recorded in `detail`, which repeats and `compare` match by, and the names
given back in `named`, and one line in the header says so. A
`JIT compiling …` or `Lock contention on …` name that carries a method the
mapping lists is shown the same way
([A minified build](collecting.md#a-minified-build)). A frame the
mapping has no place for, with its line in no range of its method, gets its
class back and keeps R8's method name. A line below the method's first range
is not one of them: R8 writes no range for a method's entry, and a thread
blocked entering a `synchronized` method is printed there, so that frame is
named back to the method, with no line. From two such frames and a tenth of
them up the header warns that the mapping is probably another build's; one
alone it only counts, since the right mapping can miss a line of a synthetic
class R8 merged. Frames that name their files after a mapping,
`r8-map-id-<id>`, are named back only by that mapping, and then no frame it
misses makes it another build's; a frame of a class R8 kept is named back
only in a build something shows is minified
([A minified build](collecting.md#a-minified-build)).

The line is the runtime's when the build kept line numbers and the
declaration's when it did not — a release build says `(File.kt:-1)` for
everything, and the declaration is where a reader opens the file anyway.
A symbol outside the checkout keeps its name and gets no file: an owner
parked in `jdk.internal.misc.Unsafe.park` is the holder waiting on something
else while holding the lock, which is a finding rather than a gap. Two files
of one name are told apart by the package in the symbol; when nothing tells
them apart the first is taken and `exact` is false.

On the hunt this was built from, the subagent spent forty-six percent of its
window reading the application to find a method whose file name had been in
the row it was shown. The whole checkout is indexed — once per `analyze`, and
only when a row has something to place — rather than one module's sources:
a lock in `domain/` is exactly the kind of place a project with several
modules has.

The checkout is the config's directory. A config kept elsewhere, to analyse
traces on their own, names it: `analyze --root <checkout>`, or `project.root`
in `echolot.yml`, a path from the config's directory. When the checkout holds
no Kotlin or Java sources while the report has rows to place or composables
to tell apart, `analyze` says so on stderr and in the report's header: every
row is then left without a file, and `composables` finds none of the
project's own to rank.

Which project a command works on is decided once, the same way for every
command and for the run log: the config `-c` names, else the nearest
`echolot.yml` from the working directory up to the top of the git checkout,
else, in a linked worktree (`git worktree add`), the main checkout's
`echolot.yml`, else the working directory, as a project not set up yet. So
`analyze`, `hunt`, `mark` and the rest run from `app/` or a build folder work
on the project above it, and `echolot` alone prints which. The main
checkout's config read in a worktree is read as `-c <main>/echolot.yml
--root <worktree>` would read it, and its run log, reports and kept readings
go into the worktree's own `.echolot/`, so two worktrees do not write into
one folder; `echolot` says so on its `config:` line, `(the main checkout's;
this is a linked worktree)`. A worktree with an `echolot.yml` of its own reads
that one, and `-c` and `--root` win over the main checkout's. A config `-c` names in a
folder of a project — a second one kept under `.echolot/` to try another
window — is that project's: the nearest `echolot.yml` from its folder up, in
the same checkout, names the project, and its run log, report and kept
readings go into that project's `.echolot/`. It is still read as written
where it is: its relative paths, `project.root` among them, are from its own
folder. The checkout is then
`--root`, else `project.root`, else the config's folder — for `analyze`,
`mark`, `anr`, `domains` and `scan` alike. `project.source_root` is gone
since 0.21.0: no command read it since 0.19.0, and a config that still has
it is refused, with the file and the line to take out.

## Two rows about one name

A name can appear under both `main_thread_block` and `main_thread_outlier`,
and they are not saying the same thing twice. The first gates on the **sum**
for that name — the work is expensive every time it runs, and the fix is in
the work. The second gates on a **single occurrence** against the median for
that same name — the work is usually fine and once was not, so the cause is
the state it hit that once: a cold cache, a lock, a first-run path, an
allocation that stalled.

Walking down to the code the same way for both wastes a round.
`main_thread_outlier` puts the median and how many occurrences it came from in
`detail`, which is also the number to hold a benchmark's percentiles against.
It also follows the worst occurrence down, through each slice that holds more
than half of the one above it, and names the way and the deepest one's time:
`mostly in performStart:org.wikipedia.page.PageActivity ›
StartupController.triggerChromiumStartup… (59.2 ms)`. A WebView's start of 59 ms
made of pieces of 10 ms at most was under `main_thread_block`'s bar piece by
piece, and no row named it (#912).

## Rows of Compose

A Compose app writes its phases into the trace with nothing set up, and they
become rows like any slice. On a large Compose app's warm start on an
SM-A515F they were 5 of the 20 `main_thread_block` rows, `Compose:recompose
×55, 224 ms` among them, and 6 of the 12 `main_thread_outlier` rows, one
`Recomposer:recompose` of 314 ms among those. Where each one sits in the trace
says what it is:

| slice | sits under | what it is |
|---|---|---|
| `Recomposer:recompose` | `animation`, the frame's first stage | the frame's recomposition, every composition whose state changed |
| `Compose:recompose` | `Recomposer:recompose`, `AndroidOwner:onMeasure`, `traversal`, or nothing | one composition: recomposed in a frame, where state changed; composed during measure, where a lazy list or another subcomposing layout composes its items; or a view composed for the first time, under `traversal` when the frame that attaches the view composes it, or under nothing |
| `Compose:applyChanges` | the same four | that composition's result applied to the UI tree |
| `AndroidOwner:onMeasure`, `onLayout` | `measure`, `layout` | a `ComposeView` measuring and placing its layout nodes |
| `AndroidOwner:draw` | `Record View#draw()` | drawing them |
| `TextStringSimpleNode::measure` | `AndroidOwner:onMeasure` | a text measured, its layout built under it as `TextLayout:initLayout` |

The self time of `Compose:recompose` is the composable functions running: none
of them has a slice of its own, so their time is the pass's, 195 of the
224 ms above. The row says that composition is expensive. No slice in the
trace says which composable.

A composable gets a name in the trace when the app adds
`androidx.compose.runtime:runtime-tracing` and the recording switches the
app's Perfetto SDK on. A macrobenchmark does it with
`-Pandroid.testInstrumentationRunnerArguments.androidx.benchmark.perfettoSdkTracing.enable=true`
in `runner.gradle_args`; without the flag, Macrobenchmark 1.5 recorded no
names. In launch and command modes, `runner.compose_names: true` switches it
on for the set and off after it ([Collecting](collecting.md#composable-names)).
Each call
is then a slice on the main thread, `fully.qualified.Name (File.kt:line)`, at
the composable's declaration.

That moves the time out of the phases' rows. On a cold start with names,
`Compose:recompose` kept 5 ms of self time out of 144, and left
`main_thread_block`; no composable came close to the 16 ms of self time a row
needs there, since a composable's time is mostly in the library's composables
under it. The `composables` detector ranks the app's own by the time they
hold, the library's under them counted in, each placed at the declaration
its name carries. On that start its rows were the navigation host, 29 ms of
its 42, an icon painter seven calls and 19 ms, six of them during measure, a
bottom bar and a button. A row's `detail` says which of the places in the
table above composed its calls: `in a first composition`, `in a frame`,
`during measure`, or `elsewhere` for any other. `echolot names <trace>
--grep '\.kt:'` lists every composable, the library's too.

From Compose 1.13, `runtime-tracing` writes the names through Tracing 2.0
into a trace the app keeps itself. `runner.compose_names` appends it to each
repeat's trace ([Collecting](collecting.md#compose-113-and-later)), which is
then one trace like any other. Android's `record_recomposition_trace.py`
zips it with the system's instead, and `analyze` reads the `.zip` as one
trace. trace_processor keeps none of the system trace's wall clock in that
merge, so when the recording began (`recorded_at`) is read off the head of
each trace in the `.zip` instead: the moment the system trace gives read
alone. A `.zip` none of whose traces carries the wall clock has no
`recorded_at`, and `analyze` says so on the run, since a set it is in is then
read by file name (#1383). The app's own track is never merged with the system's, so a call is
no longer nested under the `Compose:recompose` that composed it, though it
sits inside it in time. `detail` takes the innermost pass on the thread
that holds the call, and says the same as on a trace where the two nest
(#1382).

### What made it recompose

`composables` says which of the app's composables held the time, not why
they ran again. A round recorded with `runner.recomposition_tracing`
([Collecting](collecting.md#recomposition-tracing)) holds the cause of each
recomposition: a state written or a scope invalidated, with the stack that
did it, linked by a flow to every recompose group it set off. The
`recomposition_causes` detector reads them (#1387). A row is the cause's kind
and the first frame of its stack in the app's own code:

```
Direct invalidation · com.example.app.ui.FeedScreenKt.FeedItem$lambda$0 (FeedScreen.kt:57)
State write of MutableState · com.example.app.ui.ProfileViewModel.rename (ProfileViewModel.kt:41)
State write of MutableState<ScreenState> · via androidx.lifecycle.compose.FlowExtKt$collectAsStateWithLifecycle$1$1$1$1.emit (FlowExt.kt:179)
```

A direct invalidation names the composable whose lambda changed, the case
`composables` cannot tell from any other recomposition. A write that came
through a library, most often `collectAsStateWithLifecycle`, has the
collector's stack and not the producer's: it is named `via` the library's
frame, and the value's type in the holder keeps two state flows apart. The
rows are ranked by `groups`, the recompose groups each cause set off;
`total_ms` is those groups end to end, a nested one counted in its outer,
and `detail` names what recomposed and the value types written. A state's
value is never printed: it is its `toString()`, the app's data. The rows own
no time of the main thread, and their milliseconds are from a recording
slowed several times over, so they are read for causes, never for timing.
A report of a recording without recomposition tracing leaves the detector
out altogether.

## Once you have two of them

Everything here reads one set of traces. The question that brought you —
*it was 3 s, now it is 7 s* — has a second half that needs two, and reading
two twenty-row tables against each other by eye is the work this tool exists
to remove. That is [`echolot compare`](compare.md).
