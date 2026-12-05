# The comparison — `echolot compare`

Two Marker Reports in, one table out, sorted by how far each row moved — a
move of the main thread's own time (or the frames') that holds and is a
twentieth of the window or more first (in a window that runs to the end of
the recording, the findings the plain reading names as moved for sure
instead: 150 ms or more, not `frame_jank` or `main_thread_outlier`), a move
that does not hold last; each row's `on_main` says whose time it is, and a
pool's sum is not the scenario's time. Written
to `comparison.json` and `comparison.md` beside the report when `echolot.yml`
is found; run from a folder without one, it prints the table and writes
nothing. `echolot compare --plain` prints the same comparison in plain words
for a person, `--html` writes it as a page, `comparison.html`, and either keeps
that reading in `comparison.json` under `plain`; the table is still what an
investigation reads.

```bash
echolot compare                      # inside an investigation: previous round vs latest
echolot compare --hunt 3             # its first report against its last
echolot compare old.json new.json    # or name them
```

```json
{
  "kind": "comparison",
  "comparable": true,
  "warnings": [ { "id": "thresholds", "text": "…" } ],
  "window": { "before_ms": 1184.0, "after_ms": 2960.4,
              "delta_ms": 1776.4, "ratio": 2.5, "change": "grew",
              "shift": { "ms": 1771.2, "low_ms": 1690.5, "high_ms": 1860.0,
                         "resolves_ms": 81.4, "runs_needed": null },
              "holds": true },
  "startup": { "type": { "before": "cold", "after": "cold" },
               "before_ms": 1240.0, "after_ms": 3012.5, "delta_ms": 1772.5,
               "change": "grew", "shift": { "…": "…" }, "holds": true,
               "reasons": [ { "reason": "Running", "before_ms": 402.0,
                              "after_ms": 1273.3, "change": "grew",
                              "shift": { "…": "…" }, "holds": true }, … ] },
  "summary": { "moved": 4, "appeared": 2, "vanished": 1, "steady": 17,
               "state_changed": [ { "id": "binder_txn",
                                    "before": "silent", "after": "1 row(s)" } ],
               "not_compared": [ { "id": "io_wait", "before": null,
                                   "after": "The recording does not carry …" } ] },
  "rows": [
    { "location": "TeamRepository.loadAll", "detector": "main_thread_block",
      "metric": "self_ms", "change": "grew", "matched_by": "exact",
      "before": { "self_ms": 12.1, "min": 10.4, "max": 14.0,
                  "values": [ … ], "count": 1, "runs": "5/5",
                  "detail": "com.example.app" },
      "after":  { "self_ms": 883.4, "min": 843.4, "max": 923.4,
                  "values": [ … ], "count": 1, "runs": "5/5",
                  "detail": "com.example.app" },
      "delta_ms": 871.3, "ratio": 73.01,
      "shift": { "ms": 871.3, "low_ms": 831.3, "high_ms": 911.3,
                 "floor_ms": 5.0, "resolves_ms": 40.0, "runs_needed": null,
                 "more_runs": null },
      "holds": true, "detail": "com.example.app" }
  ]
}
```

**`change`** is `appeared`, `grew`, `shrank`, `vanished` or `steady`. Rows are
sorted by the size of the move, so the first one is usually the answer. Steady
rows stay in the JSON and are collapsed to one line in the markdown; nothing is
dropped silently.

**`holds`** answers whether the repeats support calling it a change. `shift`
is the move with the range it lies in, 95% sure, worked out from every run
after paired with every run before. `true` means the whole range is past
`shift.floor_ms` — the floor that listed the row, 5 ms or a tenth of the
before value — on one side: the move survives a re-record, and the end nearer
zero is the least it moved. Not zero: a comparison judges about two hundred
rows at once, and against zero one build set against itself held four of them
a comparison; against the floor, half a row (`holds_against: "floor"` at the
top says so). `false` means the range reaches into the floor or runs through
zero, so the runs cannot tell the move from the floor or from nothing: record
another round before concluding. `null` in both means there was nothing to test: the row is on one
side only — every `appeared` and `vanished` row — or the row has too few runs
to be 95% sure. The count is the row's own: a row found in `2/5` runs has two
values, and gets `null` with no warning above it, while `before.runs` and
`after.runs` say why. For the report as a whole four repeats a side are always
enough, and below that the `single` or `few` warning says so.

How many rows hold by chance in this project's own scenario is not a
constant: `echolot analyze <set> --noise` splits a recorded set against
itself many times, compares each pair of halves as `compare` does, and
writes `noise.md` and `noise.json` beside the report — the median and 95th
percentile of rows that hold, how many splits held any, the first runs (or
sitting) against the last, and the `--floor-ms` at which the median split
holds none. Before calling one lone `holds: true` a finding, read it there.

`shift.resolves_ms` is how far these two sets' strays reach in the direction
this move went: `holds` is `true` exactly when the medians moved further than
the floor and that together. When they did not, `shift.runs_needed` says about
how many runs a side would settle a move this size, by the square root of the
runs and assuming the next runs stray as much as these did — an order of
magnitude, not a count — and `shift.more_runs` the fewest more on each side,
`{"before": 0, "after": 1}`: with fifteen runs before and four after, more
after alone is often the cheaper round. `null` with `runs_needed` over a
hundred means more rounds will not settle it — say the move is below what
this scenario can resolve, or bring the spread down first.

**`window`** and **`startup`** are tested as a row is: `change`, `shift`,
`holds`, from each run's window and startup the reports keep; `holds` asks
the range to clear zero, one number tested once. Read
`window.holds` before the table: `false` with a window that grew means the
runs do not settle that the launch got longer, whatever the rows say. Both are
`null` where a row's would be; `window.untested` names a side whose report is
too old to keep per-run windows (analyse it again). `startup` is null unless
both sides have one; its `reasons` are the platform's split of the launch,
judged as rows but not added to `rows` — the detectors already count that
time. `compare --plain` calls no window better or worse whose move does not
hold, and no window "no clear change" whose move holds past a twentieth of
the launch: that one is `slower` or `faster`, a move under a fifth (or with
single launches overlapping) that is not called a change — the same build
recorded on two days moved up to 18%. Report it with its range and the
checks the verdict names; do not call it a regression on its own, nor
noise. A launch window closed on `reportFullyDrawn` is read to its first
frame as well, by the same rule, from `startup`: work after the first frame
can hide a move before it (a 0.5 s wait moved the startup +498 ms and the
window +165 ms). The line that reached further is the verdict,
`plain.verdict.by: "startup"` with a headline "Slower to the first frame
by …"; two lines that moved opposite ways are `no_change` with
`by: "window and startup"`. Report the first frame's move as the launch's,
with the window's beside it; the time limit is on the window.
In a window that runs to the end of the recording, whose length and
check sums hide one screen's block, a "no clear change" verdict also names
the findings that moved for sure inside checks that did not,
`plain.verdict.findings_moved`: a main-thread row that holds and moved
150 ms or more by the medians, or one in every run of one side only at
150 ms or more in each; never a row of `frame_jank` or
`main_thread_outlier`. Report such a finding with its range: it is the
table's own row, and it is what the change did there.
A window whose start or end anchor changed between the two reports (the
`config` warning names both globs) is a different stretch on each side:
when it moved by as much as the verdict names, `plain.verdict.movement` is
`not_compared` under the headline "The window changed: end anchor a → b",
while `comparable` and the rows stay as they are. Do not report that move as
the app's; compare against a report analysed with the new anchor. Two
equivalent anchors whose window did not move keep their verdict.
`frame_jank` is `not_compared` in `plain.checks` when the app drew none of
its frames in the window on one side only (`window.frames.count` of 0
there): that side had nothing to judge, so do not report its late frames
as fixed, or the other side's silence as smooth. The sentence names the
side that drew none.

**`count` before and after** separates "called more often" from "became slower
inside". `inflate` at 12 → 31 occurrences and `loadAll` growing 73× at one
occurrence are different bugs in different places. `calls` on a row judges that count:
`before`, `after` (median calls per run), `moved`, and `holds` with a range
read from each run's count. The column **Calls** in `comparison.md`, and the
note under a row's bars on the page, say only calls that moved and hold, or
followed the frame count: `N` has each side's calls, so a call move that is
not said there did not hold, or had no range. A row whose time is steady and
whose calls hold is listed all the same (`summary.calls_moved`). Only on rows of detectors whose count is
the row's own calls, slices or waits (`main_thread_block`, `binder_txn`,
`composables`, `app_init`, `gc_pressure`, `io_wait`, `monitor_contention`,
`main_thread_waits`, `main_thread_kernel_waits`, `repeated_work`, and a
project's detector whose header says `-- @calls: count`); never on
`frame_jank` (frames) or `uninstrumented_cpu` (slices on a pool). `holds:
null` with no `shift` is an older report's medians. `with_frames: true`
means the count followed the frame count (the `frames` warning): the same
effect as the time, not more calls per frame — read `per_occurrence`.

**`markers`** is the report's markers table paired across the two sides, in
the shape of `rows` with `detector: "markers"`: the project's own sections,
async ones included, which no detector reads. `calls` judges a marker's calls
per run on their own — `before`, `after`, `moved`, `holds` — so a load that ran
twice per run instead of once is a finding even when no detector row moved.
`summary.markers_moved` counts the ones that moved by time or by calls that
hold; in
`comparison.md` they are the **Markers** section.

**`names`** is the slice names of the window that are in every run of one
side and in no run of the other — `after` and `before`, each with its `runs`,
the other side's `other` (`0/n`), `total_ms` a run, `max_ms` and `threads`.
No detector reads them, so no row moves for them, and they are often the one
sign of what a change did: a busy loop with no section of its own gave no row
on either side, and the one name only the slow build had was the JIT
compilation of the method the loop is in — `JIT compiling void
com.example.app.feature.ListViewModel.prepare() …`, which is where to look.
A new async section, binder call or thread shows up the same way. Numbers in
names, and the APK's install directory, are folded; a name the other side ran
for any time at all is not listed. Three runs a side at least, or `too_few`
says nothing was looked for. `comparison.md` shows ten a side as **Names on
one side only**; `echolot compare … --names` prints every one.

**`functions`** is what ran inside a row that moved, when both rounds were
recorded with `runner.sampling`: under a blind spot that grew or shrank
(`uninstrumented_cpu`), and under `window` for the main thread's whole
window. `moved` lists each function whose share of the row's stacks moved by
more than `stacks.floor_pp` (5) points — `kind` `self` (what ran, on top) or
`inclusive` (anywhere on the stack), `before.pct` and `after.pct` the median
shares, `delta_pp`, and `shift`/`holds` read from every run's share as a
row's are. `change` `appeared`/`vanished` is a function no run of the other
side listed. `comparison.md` prints them as **Inside what moved**, five a
row: `Store.save` (inclusive) 36% → 71%, +35.7 points · holds: yes. An
inclusive method of the project's own that grew and holds is where the
markers would have gone — the round that places them can be skipped. A
row whose stacks all grew alike says no function's share moved: the whole
thread got slower. No `functions` at all, and `stacks.reason` says why: the
sampler ran on one side only (the `sampling` warning), or a side's methods
still carry R8's names (`stacks-minified`).

**`matched_by`** is `exact` or `family`. Rows are paired by name first and by
name family second — `arch_disk_io_0` and `arch_disk_io_3` are one pool.
The family pass only fires when exactly one row on each side is unmatched;
otherwise the rows stay listed as appeared and gone rather than guessed at.
A name carrying the config's `instrumentation.temp_prefix` keeps its digits in
that pass: `AGENTTMP_fill_v4` is never taken for `AGENTTMP_fill_v6`.

**`warnings`** — read before the table:

| `id` | what it means |
|---|---|
| `thresholds` | detector parameters differ. **appeared** and **gone** mean the bar moved, not that the app changed. Re-run both with `--defaults` |
| `environment` | the clock the two rounds ran at differs by the relative floor or more (10% unless `--floor-pct` says otherwise), either way, or a side carries no clock, or read its clock or thermal state in only some of its repeats. A grown row may be the device rather than the app — say so before calling it a regression. Two rounds that recorded no platform state at all get no warning |
| `environment-thermal` | the kernel throttled the device during one round and not the other: that side is slower for a reason outside the code. Only when both sides recorded thermal state |
| `environment-thermal-one-side` | the kernel throttled the device during one round, and the other has no thermal record at all. The throttled side is a slowed device; whether the other was too cannot be said — never call it cool |
| `recording` | the two sides were not recorded the same way: runner, reset policy, `runner.warmup`, the app found running at the stop on one side and stopped on the other, the trace config (data sources, atrace categories, ftrace events), or the device's animation scales or "Don't keep activities". The detectors that read what one side recorded alone are named. Rows can move for that reason alone — say it before calling one a regression. `linux.system_info` alone is not a difference: one packet before the scenario, which moves no time |
| `recording-mixed` | one side's repeats were not recorded alike (runner, reset policy, trace config or the device's settings): its medians mix two ways of recording |
| `recording-unknown` | one side cannot say how it was recorded and the other can — older traces or report, traces not from `collect`, or a `collect` from before it read the device's settings. Unknown, not "the same" |
| `version` | the reports come from different echolot versions, or one does not say which. A side that does not say leaves every row without a verdict: analyze its traces again |
| `detector-changed` | the named detectors read the trace with different code on the two sides; their rows carry no verdict, a move there may be the tool's |
| `trace-processor` | the two sides were read by different builds of trace_processor (both named; the pin against a `--tp-binary` / `toolchain.tp_binary` binary counts as two). No row, nor the window or the startup, carries a verdict, and an appeared row says nothing either: a build can move any of them with the app unchanged. Do not call a regression from such a pair — analyze both sides' traces with one trace_processor and compare again |
| `trace-processor-unknown` | one side or both cannot say which build read them. The verdicts stand; mention it, do not treat it as two builds |
| `same-traces` | both sides are one set of recordings read twice (same trace names, pid and window): every move is the tool's or the config's, and no row carries a verdict |
| `drift` | the runs of one side, or both, drift from the first to the last (that side's `drift.drifts`): its medians are no one state of the device, and a row that drifts with it can hold with nothing changed. Named with each side's `p` and the rows that follow the order closest, and with what to do for each side (that side's `drift.where`): `head`, the first `drift.head` runs stood apart, so `runner.warmup: k` next round or name to `analyze` the traces after them; `through`, it drifts from end to end, so record the two sides by turns (before, after, before, …) or hold the device with `runner.cooldown`. The verdicts stand; before acting on a row that holds, do that and compare again. A report from before the block, or before `where`, is read from its rows |
| `environment-load` | other processes took 40% or more of the CPUs' time in one round's window, 15 points or more above the other. That side ran on a busy device; the warning names the largest load. Record it again with nothing else running. The processes that draw the app are not counted (`platform_pct`), and a report from before they were left out gets no warning against one after |
| `environment-cores` | 20 points or more of the app's CPU time ran on another kind of core (little, medium, big) on the two sides. The clock can hold while the work moved: it is weighted by where the threads ran. A row can move for this alone; the scheduler moves threads with load and heat, and with work the app moved between threads. Only when both sides carry `environment.cores` |
| `sampling` | a callstack sampler ran in one round and not the other, or at another rate, or in only some repeats of one. The sampled side is slower for a reason outside the code. A round whose sampler never started counts as plain, and a report from before the field gets no warning |
| `stacks-minified` | both rounds were sampled, but a side's methods carry the names R8 gave them, so no function is compared: two builds give the same letters to unrelated methods. Point `project.mapping` at each build's mapping.txt and analyze again |
| `compile` | the two rounds ran the app compiled differently — another `filter`, or the same filter from another profile (`reason`) — or one side's repeats did. Code compiled ahead of time runs faster than code the JIT compiles as the app runs, so a row can move for that reason alone. A side whose traces held no state (the process was already running) is judged by its JIT count instead: three times the other side's methods or more, and 50 or more apart, warns. A report from before the field gets no warning |
| `instrumentation-removed` | temporary markers that are gone were taken out between the rounds, not work that went away; the slices they sat in got their self time back and are judged on their total |
| `instrumentation` | markers that appeared, each named once, carry the config's `instrumentation.temp_prefix` — markers added between the rounds, a breakdown of a blind spot, not new work: every one only the after side has, under the floor too, and none of them is in `names`. Needs that key in the config |
| `process` | two different apps. `comparable: false`, and every `holds` is `null` |
| `window` | the two windows were not defined the same way: anchors against a launch window, a launch with no `reportFullyDrawn()` call against one that ran on to the app's call, or a side whose repeats did not agree (the app called it in some and not in others). A call before the first frame in some repeats and after it in others is one window, and compared (#1279). `comparable: false`. The command refuses the pair before any table is made; the warning is what another caller of the comparison sees |
| `defaults` / `config` | one side used `--defaults` and that changed a threshold or which checks ran (not said when the config sets no thresholds), or the config's hash changed; what the reports show changed (an anchor's glob, the config's path) is named |
| `anchor-before` / `anchor-after` | that side's start or end anchor never matched in any repeat: its window runs to the edge of the trace, `comparable: false` and every `holds` is `null`. With no launch in those traces either, the runner (`runner.reset_policy`) is named rather than the config. Missed in some repeats only (`not found in 1 of 15 after repeats`): still comparable, and the remedy is to leave those traces out — the warm ones, when the set mixes cold and warm starts |
| `frames` | one side drew fewer frames in the window, by the relative floor or more. Rows whose count followed the frames carry `per_occurrence` (time per occurrence each side) and `holds: null`, and their `calls` `with_frames: true` and no verdict: their total and their count moved with the frames, not with the work. The rows that moved against the frames come first. Read `per_occurrence`, and the app's own late frames, before calling anything faster or slower |
| `runs` / `single` | different repeat counts, or a single trace with no spread to test against |
| `left-out-before` / `left-out-after` | that side's set is smaller than what it was given: the report left recordings out of its medians (`not_cold`, `ended_elsewhere`, `unfinished`, `crashed`, `no_window`), and the warning names each with why. `runs` counts what was kept; the rows and verdicts stand |
| `few` | too few repeats to be 95% sure of any move — four a side is always enough — so every `holds` is `null`. Record another round rather than read the moves as settled |
| `detectors` | the two runs did not use the same set of detectors |
| `detector-failed` | a detector failed on that side. Its rows on the other side are left out rather than called gone or new; the failure is no answer about the app |
| `not-checked-before` / `not-checked-after` | detectors that could not run on that side, because its recording or its window does not hold what they read (`checked: false` in its report). Their rows are left out on both sides rather than called gone or new, and `summary.not_compared` gives each side's reason, `null` for a side that could look. Record that side again with what they read; a window's reason, no start of the app's process, is the scenario's, and no recording changes it |
| `not-checked-both` | the same detectors could not run on either side, for the same reasons: one warning in place of the two above. They are left out of the comparison |

A row is listed as moved when it changes by more than 5 ms or 10 %, whichever
is larger — `--floor-ms` and `--floor-pct` change that. A row whose share of
repeats differs between the sides — `120.0 (1/5)` before, `(5/5)` after —
counts each repeat without it as zero, so work that now happens on every run
is listed as grew. Before and After stay the medians of the runs that found
the row, so that Δ is marked *(missing runs as 0)* and need not be After minus
Before. The calls are counted the same way, and a Calls cell so counted
carries the same mark (`calls.shares` in the JSON): it need not match `N`,
the median of the runs that found the row. The exit code is 0
whatever the comparison finds.
