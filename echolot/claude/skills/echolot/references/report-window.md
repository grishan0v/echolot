# `window` — where the window went

**`window.main_thread`** — where the window went, in milliseconds, for the
main thread only. `summary` counts detectors; this counts time, and it is the
number that decides whether a quiet report means a clean run. Four buckets and
a remainder, summed from thread states clipped to the window, so in a report
of one trace the parts add up to the whole. In a merged report each bucket is
the median of its own runs and `window_ms` is a median of its own, so the
buckets need not add up to it, above or below, with nothing missing or
counted twice; `accounted_pct`, the median of each run's own share, is the
coverage to read.

Read it before the tables. A compound stall — 40% waiting for a CPU beside 35%
blocked in the kernel — is one line here and two unrelated rows in different
sections anywhere else. And the contrast between two runs is often the finding
itself: on the same phone a freshly installed app spent 10% of its cold start
blocked in the kernel against 1% for one whose pages were already cached.

`sleeping` is one bucket and stays ambiguous on purpose: an idle looper and a
blocking call inside a message are both `S`, and telling them apart needs the
slices rather than the states. A high `sleeping` share is a question, not a
finding. `window.idle` answers it, beside the budget rather than in it.

**`window.idle`** — the main thread idle at its message queue: `ms`, the part
of `sleeping` with no slice open on the main thread (the anchor that spans
the window aside), and `stretches`, the longest runs of it, each with
`at_ms` (from the window's start), `ms` (idle in it) over `span_ms`, `after`
(the last slice of 8 ms or more that ended before it), `until` (the first
slice after it, the message the main thread woke for), and `woken_by`:
`timer` (no thread sent the wakeup: the looper's own timeout came due, a
delayed message or a `postDelayed`), `app` or `other` (a thread of the app, or
of another process, in `waker`: `thread`, and `process` for another), `end`
(still idle when the window closed) or `unknown`. A stretch is idle moments of
2 ms or more joined across work under 8 ms, kept from 16 ms of idle, ten at
most. The header splits the budget's `sleeping` into `asleep inside a
message` and `idle at the message queue` by it, and lists the three longest
stretches: `Idle at the message queue: **54.0 ms** over 61.0 ms, from 175.0
ms into the window, after <the frame>, until <the init> — woken by a timer`.
Merged, `ms` is the median, a stretch is one when the repeats agree on `until`
and on what woke it, its numbers are medians over the repeats that had it,
and `runs` says how many; the header shows those more than half had,
`echolot report --window` all.

Read it against a delay in the code. `postDelayed(r, 100)` is not 100 ms of
the scenario: what it costs is the idle a stretch measured, and only where a
timer ended it. A stretch a thread ended was waiting for that thread. And idle
on the main thread is not time the window loses: whether the window's end
waited for it is what `compare` on two builds says, with the delay and
without. A sleep inside code no slice names reads as idle — the slices are the
only evidence.

**`window.critical_path`** — what the window's end waited for, walked back
from it: while a thread ran or waited for a CPU it was the path; while it
slept, the path is the thread that woke it, and so on back to the window's
start, across processes, binder replies and a lock's owner. trace_processor's
walk (`sched.thread_executing_span`). `root` is the thread walked from:
`thread`, `main`, and `by` — `end_anchor` (the thread the end anchor that
closed the window is a slice on) or `main_thread` (a launch, or an end anchor
on no thread). `ms` is the path, `window_ms` the window, `before_ms` the
stretch before the root thread had a state (on a launch, the process being
made), `app_ms` and `outside_ms` the path on the app's threads and on other
processes. `by_thread` sums the path per thread of the app (`thread`, `main`)
and per other process (`process`), each with `ms` and the budget's buckets —
`sleeping` on the path is a sleep no thread ended (a timer, an interrupt, a
wakeup the trace kept no waker for), the end waiting on it. Which wakeups
were interrupts comes from the kernel's flags where the trace keeps them,
and is guessed where it keeps none, as in traces recorded before `collect`
asked for ftrace's compact form. `by_thread` lists eight at most, the rest
in `rest_ms`. `segments` are the longest stretches of the path off
the root thread, eight at most, in time order: `at_ms`, `ms`, the thread (and
`process` for another), `states`, `slice` (what that thread was in) and
`waiting_in` (the slice the root was waiting in; null with the main thread
idle at its queue). Absent — null — for the whole trace, an end anchor that
matched nothing, and a trace with no `sched_waking`. The header says it in a
line under the budget, `Critical path to the window's end, from the main
thread: **226 of 262 ms**, 34 ms of it in other processes — the main thread
171 ms (…) · system_server 24 ms · …`, and the three longest segments as
`Waited on: …` lines. Merged, every number is a median, a thread a repeat's
path did not cross counted as zero there, with `runs`; a segment is one when
the repeats agree on its thread (another process's by the process), `slice`
and `waiting_in`, and the header shows those more than half had.

Read it before deciding what to cut. A cost on the main thread that is not on
the path does not bring the end closer: the end was waiting on something
else, and that is the thread, the process or the timer the path names. A
`Waited on` line is where the root waited and on whom; the thread's own
states say whether that thread was the cost (on a CPU) or was held up itself
(waiting for a CPU, blocked in the kernel). One recording's path says what
the end waited on, not what a change would move: that is `compare`.

`accounted_pct` short of 100 means the main thread had no state for part of
the window — the process started inside it, the thread slept from before the
recording (below), or the recording has a hole. The
shares are then of what was seen rather than of the scenario. The report
warns below 95%; a smaller shortfall passes without a word.

A launch window (`window.defined_by`) always starts before the process does:
it opens at the intent. That stretch is measured apart, as
`before_process_ms`, from the window's start to the main thread's first
state, and the header names it as a share: `13% before the process started`.
It is the launch's own time and no hole, so the warning counts it as
accounted for and fires only on what is still missing. It equals the
startup's `launch_delay`. Zero when the process was already running, as on a
warm or hot start.

A main thread asleep since before the recording began has no state either:
the kernel writes one when a thread is switched or woken, and an app idle
at its message queue as the recording starts — a scroll whose script starts
a moment later, a whole trace of an app left open — has none until its first
wake. That stretch is measured as `asleep_before_ms`, from the window's start
to that wake, and named in the header as `25% asleep from before the
recording`; it too counts as accounted for in the warning. It is set only
when the trace says so: the thread's first state anywhere in the trace is
that wake, inside the window, and the trace saw neither the thread nor its
process created. On a phone that writes no wakeup of the main thread, that
first state is its first switch in, `Running`, and reads the same, except in
a launch window, where it stays `before_process_ms`. A process that started
inside the window keeps the warning that it did not exist before then. Part
of the stretch can fall before the scheduler's records begin at all —
perfetto turns ftrace on a moment after the recording starts, as much as 2 s
on a slow phone — and the thread was asleep when they began.

**`in_rows_pct`** — how much of the main thread's window the findings cover,
each moment counted once however many rows describe it; `in_rows_ms` is the
same in milliseconds. Read it instead of adding up `self_ms`. A disk wait
inside a slice is in `io_wait` and in the slice's self time, a binder
transaction on the main thread is in `binder_txn` and in `main_thread_block`,
and the sum can pass 100% without a single row being wrong. The markers table
is not in it. `in_rows_uncounted` names a detector whose rows could not be
placed on the timeline, and the share is short by those rows.

Read it with the budget. A low share with the main thread mostly `sleeping`
means it waited — for work elsewhere, or for nothing at all — and the findings
on the main thread do not say which. Work it waited for, if the report has it,
is in the rows about other threads: `uninstrumented_cpu`, `io_wait`, a
background `binder_txn`. A low share with the main thread mostly on a CPU
means it ran code no row names: slices below the thresholds — `echolot names`
shows which. Its time outside every slice is `uninstrumented_cpu`'s row on
the main thread once it clears that detector's bar, and `mark` names where
markers go in it.

**`window.crowding`** — the app's threads against the device's cores, moment
by moment: `peak`, the most of them running or ready to run at once,
`above_cores_ms`, how long there were more than `cores`, and `threads`, how
many had a state in the window. Merged, the medians. The header prints it
under the budget when the threads outnumbered the cores: `App threads: up to
27 running or ready at once on 8 cores, more than 8 for 245 ms of the
window.` On a large app's launch that was the case behind the main thread's
wait for a CPU: half of it was spent behind the app's own work. Read it with
`waiting_for_cpu` and with `runnable_starvation`'s row for the main thread.

`crowding.outside` is the other side of the crowd: `pct`, the share of the
window's CPU time (cores × its length) that processes other than the app
took, and `top`, the three largest, processes of one name and uid together.
The processes that draw the app and record it are in neither:
SurfaceFlinger, the composer and allocator HALs, the display and GPU drivers'
threads, system_server, SystemUI, the home screen, zygote, and Perfetto's
daemons with adbd. They are busy whenever the app draws, so their share is
`platform_pct`, on its own: 47% of a 287 ms Wikipedia cold start on an
SM-F711B, which left 9–17% in `pct`. At 40% or more the header warns that the
app ran on a busy device and names the largest load, and the crowding line
puts the app's waits behind those processes too. Merged, the median, with
`pct_max` and the names from the repeat where they took most. The share of
the main thread's core others held (`runnable_starvation`) is no measure of
this: 35% at rest, 42% with eight busy loops taking 68% of the device.

**`window.frames`** — how many frames the app drew in the window, by the
frame timeline (`count`; merged, the median with each run's in `values`).
`null` without a frame timeline. `compare` reads it: in a scripted scroll or
drag the window is the gesture's length, and a build that janks draws fewer
frames in it, so work done once a frame shrinks with them. `late` is how many
of them the app made late — the frames `frame_jank`'s rows tag `Self Jank`,
not the ones never shown (`Dropped Frame`) — with each run's in
`late_values`; `compare --plain` judges a window that runs
to the end of the recording by their share, since its length cannot move.
`unjudged`, when there is one, is a surface a thread of the app presented
frames on that the timeline does not hold — a `SurfaceView` a map or a game
draws into with Vulkan or GL — none of which `count`, `late` or `frame_jank`
judged: `surface`, `thread`, `call` (what the thread presented with,
`QueuePresentKHR` or `eglSwapBuffers…`), `presents`, and `judged`, how many of
them the timeline holds; merged, the medians, each run's presents in `values`
and `runs`, the repeats that listed it. Merged, a surface is one by its name
with the runtime's numbers folded, an identity hash among them, and is named
after the first repeat that listed it; one whose median is no frame (listed
in fewer than half the repeats) stays here unsaid: no view of the report
names it.

**`window.drawn`** — how many frames the app's threads drew in the window, by
their `DrawFrame` and `Choreographer#doFrame` slices (`count`; merged, the
median, with `none`, the repeats that drew nothing, out of `runs`). `null`
when nothing in the trace drew a frame, which says the categories were not
recorded, and when the window closed before the app's first frame in a trace
the process was born in (`bindApplication` to `activityStart`): nothing was
drawn yet, so the count says nothing. A repeat that drew none never reached its screen: the markdown says
so first, and nothing else in that report is about the scenario. Look at the
phone, not at the code. `collect` reads the same on its first repeat and stops
the round there.

**`window.startup`** — the app's launch as Perfetto's standard library
measures it, when the trace holds one: `type` (cold, warm, hot), `dur_ms` from
the intent to the first frame, and `reasons`, every millisecond of it given to
one cause — `bind_application`, `activity_start`, `choreographer_do_frame`,
`binder`, `io`, `monitor_contention`, `launch_delay` (before the app's main
thread ran at all), the thread states for the rest. The header prints it under
the budget: `Startup: cold, 1359 ms from the launch to the first frame: 42%
bind_application · 13% monitor_contention · …`. In a merged report
`values` holds each repeat's `dur_ms` and `reason_values` each reason's, a
repeat without the reason as 0: `compare` tests the startup with them.

It is the platform's measure, not the window, and `from_window_start_ms` and
`from_window_end_ms` say where it sits against the window, negative for
before; the header says it in words when they differ. A window opened at
`bindApplication` misses the launch's first hundred milliseconds, and one that
runs to the end of the recording holds seconds after the first frame. For a
cold-start question, read the startup's reasons before the window's tables:
they divide the time the user waited, and nothing else. Absent when the trace
holds no launch of this app.

With several launches in one trace, the one described is the one that shares
the most time with the window. For a launch window it is the launch the
window was built from, whatever came after it: the startup then begins with
the window, and `from_window_end_ms` is how long before the window's end the
first frame came, zero when no `reportFullyDrawn()` call moved the end.

**`window.main_thread_name`** — the main thread's name as the trace has it,
of the first repeat as `pid` is: Perfetto UI titles its track by it and the
tid, and the window's link in `report.md` pins that track (`at` in `echolot
guide report-columns`). Absent from a report written before it.
