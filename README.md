<p align="center">
  <img alt="echolot cli, an Android profiling tool" src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/echolot-light.png" width="420" height="330">
</p>
<p align="center">
  Turns a huge Android trace into 20 rows of facts an AI agent can actually use.
</p>
<p align="center">
  <a href="https://github.com/grishan0v/echolot/actions/workflows/checks.yml"><img alt="checks" src="https://img.shields.io/github/actions/workflow/status/grishan0v/echolot/checks.yml?branch=main&label=checks&logo=githubactions&logoColor=white"></a>
  <a href="https://pypi.org/project/echolot/"><img alt="PyPI" src="https://img.shields.io/pypi/v/echolot?logo=pypi&logoColor=white"></a>
  <a href="https://pypi.org/project/echolot/"><img alt="Python versions" src="https://img.shields.io/badge/3.10--3.14-blue?logo=python&logoColor=white&label=python"></a>
  <a href="https://github.com/grishan0v/echolot/blob/main/LICENSE"><img alt="License" src="https://img.shields.io/badge/license-MIT-blue"></a>
  <br>
  <a href="https://grishan0v.github.io/echolot/agent-layer/#installing-the-plugin"><img alt="Claude Code: plugin" src="https://img.shields.io/badge/Claude_Code-plugin-brightgreen?logo=claude&logoColor=white"></a>
  <a href="https://grishan0v.github.io/echolot/agent-layer/#installing-the-plugin"><img alt="Codex: plugin" src="https://img.shields.io/badge/Codex-plugin-brightgreen"></a>
  <a href="https://grishan0v.github.io/echolot/agent-layer/#installing-the-plugin"><img alt="Cursor: plugin" src="https://img.shields.io/badge/Cursor-plugin-brightgreen?logo=cursor&logoColor=white"></a>
</p>
<p align="center">
  <a href="https://grishan0v.github.io/echolot/">Docs</a> ·
  <a href="https://github.com/grishan0v/echolot/releases">Releases</a> ·
  <a href="https://github.com/grishan0v/echolot/blob/main/CONTRIBUTING.md">Contributing</a>
  <br>
  <b>English</b> · <a href="https://github.com/grishan0v/echolot/blob/main/README.ru.md">Русский</a>
</p>
<br>

echolot tells you why an Android app is slow. It records the app on your
phone, reads the recording the way a performance engineer would, and says in
plain words what took the time and where in the code it is. You do not need
to know profilers to start.

- **Finds the line to fix.** From a slow screen to a file and line, with the
  numbers that prove it.
- **Same answer, every run.** A pinned `trace_processor`: the same trace always
  gives the same report.
- **No tracing code needed.** Works on apps with zero `trace {}` calls; it
  places temporary markers itself.
- **Works with your agent.** A plugin for Claude Code, Codex and Cursor; any
  other agent via `echolot guide`.

## Install and open the page

```bash
pipx install echolot
cd path/to/your/android/app
echolot ui
```

`echolot ui` starts a small server on your computer and opens its page in
your browser. You need Python 3.10 or newer, `adb` on `PATH`, and a
phone with USB debugging on. The whole list, with what the first run
downloads, is in [Collecting traces](https://grishan0v.github.io/echolot/collecting/).

## A walk through the page

The screenshots are from [My Expenses](https://github.com/mtotschnig/MyExpenses),
an open-source app for personal finances, checked on a Xiaomi Redmi 10C.

### 1. Is everything ready

<p>
  <img alt="The start page: ready to check the app, with this computer, the phone and the app all ready." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-ready.png" width="880">
</p>

The page opens on where things stand. **Readiness**, on the right, checks
this computer, the phone and the app. A tick is ready. A red line says what
is in the way, and **More** says what to do about it, for example to allow
USB debugging on the phone. With several devices attached, it lists each by
model and marks the one echolot records on; press another to record on it.
When everything is ready, the head says so, and its button starts a check.

### 2. Set the project up

<p>
  <img alt="Setting a project up: the one command to run, and what is not ready yet." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-setup.png" width="880">
</p>

In a project echolot has not seen, the head says **Set the project up**,
and the card under it gives the one command to run: `echolot init`, in a
terminal opened in the project's folder. It installs echolot's files for the
agent and checks this computer; then press **Refresh**. Readiness says what
else is in the way, such as a build of the app that cannot be measured yet,
and how to put it right.

### 3. Check the app on the phone

<p>
  <img alt="A check under way: launch 3 of 5 is recording, two launches are done and two are to come." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-check.png" width="880">
</p>

**Check the app** launches the app on the phone a few times, records each
launch and reads the recordings. The line beside **Launches** says how many
and about how long. While it runs, the page shows which launch it is on and
the stages of that launch, from closing the app to saving the trace, and
**Stop** ends it. Nothing in your code changes.

### 4. Read the report

<p>
  <img alt="The report: how long the launch takes against the limit, and the checks that need attention." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-report.png" width="880">
</p>

The report opens as a page. Its first line is the answer: how long the
launch takes, and whether that is within your limit. Beside it are the
fastest, the median and the slowest launch, and how the main thread spent
the time. Each check that found something has a tile of its own: what it
found in plain words, how much time it took, and **Details**. **Open in
Perfetto UI** opens the recording itself.

### 5. Compare with an earlier run

<p>
  <img alt="The comparison: the launch got slower by 287 ms, and the two checks that got worse." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-compare.png" width="880">
</p>

Change the code, install the new build and press **Check again**. The new
report is compared with the one before it, and **Comparison** says whether
the app got faster or slower, by how much and how sure that is across the
launches, and which checks moved.

### 6. Ask the agent when the answer is not enough

<p>
  <img alt="Dig deeper: the checks flagged for the agent, before it starts." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/ui-dash-dig.png" width="880">
</p>

A report says what is slow; an agent finds where in the code and what to
change. **Flag** the checks to start from and press **Dig deeper**. Before
anything starts, the page says what the agent will be asked and which checks
it starts from, who runs it, how long it takes and what it does on the
phone. **Start** runs your own Claude Code or Codex on this computer, and the
page shows its rounds as they come in. Its answer opens as a page too.

Every line and button of the page is in
[The page in the browser](https://grishan0v.github.io/echolot/ui/).

## What it catches

echolot runs seventeen SQL detectors over a Perfetto trace. Each one that finds
something becomes a section of the report. One of them, `recomposition_causes`,
reads only a recording made with recomposition tracing, for debugging, and
is left out of the report of any other:

<p>
  <picture>
    <source media="(max-width: 767px)" srcset="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/detectors-narrow.svg">
    <img alt="The detectors, and what each one catches." src="https://raw.githubusercontent.com/grishan0v/echolot/main/docs/assets/detectors-wide.svg" width="880">
  </picture>
</p>

<details>
<summary>The table as text</summary>

- `main_thread_block`: Where the main thread spent its time
- `main_thread_outlier`: Single occurrences far longer than the same work usually takes
- `app_init`: What ran after the Application was created, before the first Activity
- `anr_risk`: Stretches where the main thread never got back to the message queue
- `anr`: ANRs the system recorded during this trace
- `monitor_contention`: Monitor contention
- `binder_txn`: Long binder transactions
- `io_wait`: Threads the kernel put to sleep waiting for the disk
- `runnable_starvation`: CPU preemption (runnable but not running)
- `main_thread_waits`: The main thread's waits on the app's own threads
- `main_thread_kernel_waits`: The main thread held in the kernel by the app's own threads
- `gc_pressure`: Garbage collector pressure
- `frame_jank`: Frames that missed their deadline
- `composables`: The app's composables, by the composition time they hold
- `recomposition_causes`: What made the app recompose
- `uninstrumented_cpu`: Blind spots: threads burning CPU with no instrumentation
- `repeated_work`: The same work reached from more than one place

</details>

## Where to go next

- **The command line.** `collect`, `analyze` and `compare` without the page,
  and what to read in what order: [the documentation's first page](https://grishan0v.github.io/echolot/).
- **An agent.** The plugin for Claude Code, Codex and Cursor, and what to type
  in it: [installing the plugin](https://grishan0v.github.io/echolot/agent-layer/#installing-the-plugin).
- **CI.** One step after the benchmark compares each run with the last good
  one: [In CI](https://grishan0v.github.io/echolot/compare/#in-ci).
- **The report.** What `report.md` and `report.json` hold, with a whole
  example: [Analysing](https://grishan0v.github.io/echolot/analysing/).
- **Detectors.** What each one reads, and how to write your own:
  [Detectors](https://grishan0v.github.io/echolot/detectors/).
- **Configuration.** `echolot.yml` field by field:
  [the config reference](https://github.com/grishan0v/echolot/blob/main/echolot/claude/skills/echolot/references/config.md);
  the three ways to record a scenario: [Collecting traces](https://grishan0v.github.io/echolot/collecting/).
- **Determinism.** Why the same trace always gives the same report, and how to
  work offline or behind a proxy: [Determinism](https://grishan0v.github.io/echolot/determinism/).

All of it is at [grishan0v.github.io/echolot](https://grishan0v.github.io/echolot/), with a
search, or the same pages [on GitHub](https://github.com/grishan0v/echolot/tree/main/docs):
[Collecting](https://grishan0v.github.io/echolot/collecting/) ·
[ANRs](https://grishan0v.github.io/echolot/anr/) ·
[Marking](https://grishan0v.github.io/echolot/mark/) ·
[The page in the browser](https://grishan0v.github.io/echolot/ui/) ·
[Analysing](https://grishan0v.github.io/echolot/analysing/) ·
[Comparing](https://grishan0v.github.io/echolot/compare/) ·
[Calibrating](https://grishan0v.github.io/echolot/calibrate/) ·
[Determinism](https://grishan0v.github.io/echolot/determinism/) ·
[The agent layer](https://grishan0v.github.io/echolot/agent-layer/) ·
[Privacy](https://grishan0v.github.io/echolot/privacy/) ·
[Terms of use](https://grishan0v.github.io/echolot/terms/) ·
[Detectors](https://grishan0v.github.io/echolot/detectors/) ·
[Reflect](https://grishan0v.github.io/echolot/reflect/)

## Help and contributing

echolot is alpha software, as its classifier on PyPI says
(`Development Status :: 3 - Alpha`), and it changes from release to release:
[Releases](https://github.com/grishan0v/echolot/releases) lists what each one
changed.

- **A question, or an idea not ready to be an issue:**
  [Discussions](https://github.com/grishan0v/echolot/discussions).
- **A bug or an improvement:** an [issue](https://github.com/grishan0v/echolot/issues),
  from its template. Every open issue is a card on the
  [Echolot Roadmap](https://github.com/users/grishan0v/projects/1).
- **A change of your own:**
  [CONTRIBUTING](https://github.com/grishan0v/echolot/blob/main/CONTRIBUTING.md)
  says how to run the checks and open a pull request. Everyone taking part
  follows the [Code of Conduct](https://github.com/grishan0v/echolot/blob/main/CODE_OF_CONDUCT.md).
- **A vulnerability:** privately, the way
  [SECURITY](https://github.com/grishan0v/echolot/blob/main/SECURITY.md) says,
  not in an issue.

## License

[MIT](https://github.com/grishan0v/echolot/blob/main/LICENSE)
