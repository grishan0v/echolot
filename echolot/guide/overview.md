# echolot — how to work with it

You are an AI agent in a repository that uses echolot. This is what the tool
is for and the order to use it in. Printed by the package itself, so it can
never be out of step with the version installed.

## The one rule

**Never open the trace yourself.** No hand-rolled TraceProcessor, no ad-hoc
SQL, no reading `.perfetto-trace`. A trace is tens of megabytes and hundreds of
thousands of slices; everything you need arrives as a table of about twenty
rows, one per detector, and each detector's own rows are one command away.

Live proportions, measured on a large Kotlin app's cold start, five repeats,
default thresholds: twelve detectors fired with 255 rows, and `report.json`
holds every one of them in about 240 KB. What `analyze` prints to you is the
overview, about 3.5 KB; `echolot report -d <id>` gives one detector's first
five rows: a row found in every repeat before a longer one found once.

If the report seems to be missing something, that is not a reason to open the
trace. It is a reason to fix the config (anchors that did not match, the wrong
process), to add instrumentation and record again, or to add a detector.

## Ask the tool where you are

Do not guess the next step from the state of the repository. The tool knows:

```bash
echolot                 # where things stand, and one line saying what is next
echolot status --next   # the same as one word, for switching on
```

| `next` | what to do |
|---|---|
| `upgrade` | the `.claude/` layer here was written by a newer echolot than the one installed, or its manifest names a version the installed one cannot read, and the installed one writes nothing into it. Show the `layer` line to the human as it is — it names both versions and the command to upgrade — and stop. Do not run `echolot init`: it refuses |
| `init` | run `echolot init`, then run `echolot` again. Brought here by the echolot plugin's skills, it is `echolot init --for plugin`: the plugin brings the skills, and `.claude/` would be a second copy. In Codex it is `echolot init --for plugin,codex`, which also writes the rule that lets echolot out of the sandbox |
| `doctor` | run `echolot doctor`, show what failed, stop — no report is trustworthy until it passes |
| `setup` | build `echolot.yml` — run `echolot guide setup` |
| `fix-config` | show the parse error, ask the human to fix `echolot.yml`, stop |
| `resume-or-new` | an investigation was left open. Show `echolot hunt` and ask the human: carry on (`echolot hunt --resume`, then `echolot guide hunt` inside it), start a new one (`echolot guide hunt`, which opens it), or a new report outside it (`collect`, then `analyze`, both without `--hunt`) |
| `init-force` | files in `.claude/` may carry edits made here, and `echolot init --all` would overwrite them. Run `echolot init`, show the files it marks `≠`, and ask the human: overwrite them (`echolot init --all`), or keep them. Either way, go on as for `hunt` |
| `fix-settings` | `.claude/settings.json` does not parse, and no flag of `init` can fix it. Show the `layer` line — it says what to merge in — and tell the human to fix the file by hand, then go on as for `hunt` |
| `hunt` | find the regression — run `echolot guide hunt` |

A request in words is not always a hunt. An ANR, a freeze or a crash
console's issue is `echolot anr <the report's file> --root .`; traces already
on disk with no device are `echolot analyze` over them, then `echolot report`;
a measurement with nothing to blame — a baseline, "just measure" — is
`echolot collect`, then `echolot analyze` over what it printed. All three run
outside any investigation: no `--hunt`, nothing filed, the open one left as it
was. Only a regression to find is a hunt, and with an investigation open the
human is asked first whether to carry on with it or start a new one: opening a
new one closes it.

## The order of work

```bash
echolot doctor -q                               # does this environment compute correctly?
echolot collect -c echolot.yml -n 5             # capture traces, when there are none
echolot analyze .echolot/traces -c echolot.yml  # the report, of one scenario's set
```

A config can name several scenarios under `scenarios:`, and `echolot status`
lists them. `collect`, `analyze` and `report` then take `--scenario <name>`,
and inside an open investigation (`--hunt <n>` for `collect` and `analyze`)
its scenario without the flag.

A `collect` that fails or is stopped ends with what it left that is of no
further use — half a set, copies in the benchmark's `build/`, a recording on
the phone — and `echolot clean`, which deletes exactly that list and asks
first. Say it to the person; `--yes` is theirs to give. The traces a failed
round kept beside the set (`-failed-`) explain the failure, and wait until a
round of the scenario passes.

`analyze` writes `.echolot/out/report.json` for you and `report.md` for humans,
in `.echolot/out/<scenario>/` for each of several scenarios. To you it prints
the overview `echolot report` prints; `report.md` goes to a terminal only, or
anywhere with `--full`.
**Read the json** — it has a stable schema — through `echolot report`: what
fired, `--detector <id> --top 5` for one detector's rows with the evidence
kept short, `--window`, `--markers`, `--json` for any of them. Cutting the
file up with jq puts a window's worth of json into your context for a line.

```bash
echolot compare                            # what moved since the previous round
echolot compare --hunt <n>                 # an investigation's first report against its last
echolot compare <before.json> <after.json> # or name the two reports
```

`compare` answers the other half of the question the report cannot: which rows
appeared, which grew, and whether the repeats support calling that a change.
Read `holds` before acting on a row — `false` means the runs disagree among
themselves by more than the row moved. Read the warnings above the table
first: under `version`, `detector-changed`, `trace-processor` or `same-traces`
a row has no verdict because the tool, not the app, may have moved it —
analyze both sides' traces with one echolot and one trace_processor; under `recording` the two sides were recorded
differently, and a row can move for that reason alone.

## When a sandbox is in the way

echolot needs a port on localhost, where trace_processor runs, and the adb
server, which is how `collect` reaches the phone. A sandbox with no network
refuses both, and Codex runs commands in one by default. `doctor`, `analyze`
and `collect` then say so and name the way out; nothing is wrong with the
install. If your client lets you ask to run a command outside its sandbox, ask
for the echolot command, with that message as the reason. Otherwise show the
message to the human and stop: letting echolot out is theirs to approve.

- Codex: approve running `echolot` outside the sandbox when it asks, or let
  it out for good with the rule `init` writes into
  `.codex/rules/echolot.rules` when `codex` is among its agents — the `codex`
  line of `echolot` names the command. `init` has to run outside the sandbox
  for that, since Codex keeps `.codex/` read-only inside it. Codex reads the
  rule when a session starts, in a project it trusts, and a rule covers a
  command line that is echolot alone: run each `echolot` command on its own,
  with the trace files or their directory named (`echolot analyze
  .echolot/traces`). `git status && echolot doctor -q` runs whole inside the
  sandbox, and so does a `.echolot/traces/*.perfetto-trace` — Codex does not
  look inside a line with a glob.
- Claude Code, with its sandbox turned on: `"echolot *"` in
  `sandbox.excludedCommands`.

Letting the one command out is the fix. Turning the network on for every
command in the session is wider than it needs to be, and the first download of
trace_processor still has nowhere to go: perfetto keeps it outside the
workspace.

## Reading the report

A few things you will get wrong without being told.

**Silent detectors matter as much as firing ones.** They stay in the report
with empty `rows`. Silence means that ground was checked and is clean — do not
go there. Unless the detector says `checked: false`: the trace did not hold
what it reads, `reason` says what, and its empty `rows` say nothing about the
app. report.md names those apart from `Silent`.

**`self_ms` versus `total_ms`.** Self time, with children subtracted, is where
the time actually went. `traversal` with `total_ms: 354` and `self_ms: 79` does
almost nothing itself; dig into its children. Never add `total_ms` across rows:
they nest inside one another. Nor `self_ms` across detectors: a disk wait
inside a slice is in both. How much of the window the findings cover is
`window.main_thread.in_rows_pct`, each moment counted once.

**Warnings inside `window`.** If `start_anchor.matches == 0` or
`end_anchor.matches == 0` the window ran to the edge of the trace and none of
the numbers are about your scenario.
A scenario with `window: launch` has no anchors: `window.defined_by` says
what closed it, the launch's end, the end of the launch a splash handed
the start over to, or the app's `reportFullyDrawn()`, and
`defined_by_runs` in a merged report means the repeats did not agree: the app
called it in some and not in others. A call before the first frame is the
same window, counted in `before_first_frame_runs`, and not a disagreement.
`window.after` is what the app drew after a launch closed on its first
frame; with `material: true` the header's `After the window:` line says the
content may have come after the window.
Same for `process_alternatives` — you may be analysing the wrong process. Fix
the config rather than hunting a problem.

**Silence is relative to the thresholds.** The report's `config` field and
`detectors[].params_source` say whether the numbers are the shipped defaults or
calibrated ones. Calibrated on the very runs that hold the regression means the
bar sits above it: look with `echolot analyze … --defaults` before calling a
run clean.

**`frame_jank` is about single frames, not totals.** Most of the others
aggregate by name and gate on sums, which is right for "cold start got slower"
and blind to a heavy tail: one 86 ms frame among thousands disappears into
every sum there is. This one reads SurfaceFlinger's per-frame record instead,
so it needs no instrumentation and answers a question the sums cannot.

Its `total_ms` and `max_ms` are time **past the deadline**; the frame's own
length is in `detail`, which is where a benchmark's percentiles can be matched.
`detail` also leads with the platform's verdict on whose deadline was missed —
`Self Jank` is the app, `Other Jank` is the compositor and is not something to
go into the code over. `Buffer Stuffing` is neither: frames queued behind the
one before reach the screen late and smoothly, latency rather than stutter, so
that row counts its frames with 0 past the deadline and comes after every late
frame. A frame that also missed a deadline keeps the miss's tag, and its
overrun includes the wait in the queue.

Its silence is ambiguous: no bad frames, and no frame timeline in the trace at
all, look the same. Android 11 and below have none, and neither does a capture
that did not ask for it. Check before calling a scenario smooth.

It judges the app's windows and nothing else. A map, a game or a video a
thread of the app draws into a `SurfaceView` with Vulkan or GL has no frame in
the timeline; the report says how many it presented there, on which thread and
with which call (`window.frames.unjudged`), and a silent `frame_jank` says
nothing of them.

## From a finding to the code

1. A firing detector gives a `location` — a slice or thread name.
   A row with `code` has already been placed: `places[].file` and `.line`
   name the method that waited for a lock and the one holding it, or the
   class a View slice is. Open that; skip the grep.
2. The `domains` section of `echolot.yml` maps that name to a module and file.
3. Not in `domains`? Run `echolot domains --root .` — it maps literals inside
   `trace("...")` and names kept in a `const val` and passed through the
   project's own wrapper; a hint ending in `via X` names what to grep for at
   that line. Still nothing? Grep the repository for the slice name: a literal
   survives minification and is found exactly, and a constant's declaration
   is one grep away from its calls.
4. Nothing found? The slice is most likely a system one (`bindApplication`,
   `Choreographer#doFrame`, `binder transaction`).

When `uninstrumented_cpu` fires there is no code behind the finding by
definition: the thread burned CPU with no instrumentation. That is an address
for adding `trace{}`, not the location of a bug. A recording with callstack
samples narrows the address in the same round: the end of the row's evidence
names what ran on the stacks, then `ours:` and the nearest method of the
project's own under it, and `code` gives that method's file. `ours: none` is
work a pool ran with its caller off the stack; `ours: cut` is a stack that
ended in the framework before anything of ours.

**`main_thread_outlier` is not `main_thread_block` again.** One gates on the
sum for a name and answers "where did the time go"; the other gates on a
single occurrence against the median for that same name and answers "which one
was out of line". A name in both is telling you two things.

They lead to different places in the code. Expensive every time means the fix
is in that work. Usually fine and once not means the cause is the state it hit
that once — a cold cache, a lock, a first-run path. `detail` carries the median
and how many occurrences it came from, which is what to hold a benchmark's
percentiles against.

## Watch your context

The loop generates a lot of raw output — reports, repository searches,
instrumentation diffs, several rounds. If your host can start a subagent, hand
the loop to one, with none of this conversation: `echolot guide hunt` says
what to give it, and `echolot guide loop` is its instructions. Then wait for it
rather than ending your turn while it runs. Its conclusion is the whole answer,
and a host that only hands it back on a later turn may not get one. Return the
conclusion alone. If it cannot run a separate context,
work in short passes and keep raw output out of the conversation: read
`report.json`, quote the two or three rows that matter, and drop the rest. A
window filled with raw output is where the instability this tool exists to
remove comes back.

## Reporting back on the tool itself

When the question is about echolot rather than the app — how a session went,
where the tool got in the way — that is `echolot reflect --last`, run from the
project you worked in.

Claude Code and Codex have a reader for their transcripts. From any other
client the report is built from the tool's own run log, `.echolot/log/runs.jsonl`: which
commands ran, when, for how long, with what exit code. It is smaller, and it
names under **Not checked** every check it could not make. Read that section —
a check listed there found nothing because it had nothing to look at, which is
not the same as finding nothing wrong.

## Boundaries

The tool **localises one specific regression**: you know "it was 3 s, now it is
7 s" and need to find where. It does not search for the unknown across a pile
of traces.

Thresholds are tied to a device and a scenario. When either changes, run
`echolot calibrate` on known-healthy runs instead of nudging numbers by hand.

## More

```bash
echolot reflect --last  # how this session went, and what to change in the tool
echolot compare --help  # the forms it takes and the floor it uses
echolot guide setup     # building echolot.yml for a project that has none
echolot guide hunt      # a hunt: the facts, the investigation, handing over the loop
echolot guide loop      # the loop itself: from a report down to a place in the code
echolot guide report    # how to read a report, and the topic for each key; also config, naming, collect
echolot guide anr       # the app stopped answering: reading an ANR report, and measuring one
echolot explain <id>    # one detector: what it reads, its thresholds here, its columns, its rows
echolot --help          # every command, grouped by who runs it
```
