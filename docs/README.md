# echolot documentation

[← back to the README](../README.md) · **English** · [Русский](ru/README.md)

Sixteen documents. If you are here for the first time, start with the page in
the browser: `echolot ui`, run in your app's project, sets it up, checks the
app on the phone and says in plain words what is slow.
[The page in the browser](ui.md) goes through it.

The same steps from a terminal, without an agent:

```bash
# record the scenario five times, and build the report from those traces
echolot collect -c echolot.yml -n 5
echolot analyze .echolot/traces -c echolot.yml

# what changed since an earlier report
echolot compare before.json .echolot/out/report.json
```

An agent runs them for you once its plugin is in: see
[installing the plugin](agent-layer.md#installing-the-plugin) for Claude Code,
Codex and Cursor. In CI it is one step after the benchmark,
[the action](compare.md#the-action).

After that, read the documents in the order of the workflow:
**collect → mark → analyse → compare → calibrate**. The rest explains why the
tool is built the way it is.

---

## Using it

The path from a device to an answer, in the order you walk it, the page in the
browser first.

| document | read it when |
|---|---|
| 🖥️ **[The page in the browser](ui.md)** | you are new to this, or would rather look than type — `echolot ui` shows whether this computer, the phone and the app are ready, sets a project up for how the app opens, checks the app at the press of a button, opens the reports as pages, and starts your own Claude Code or Codex on the checks you tick; what the local server answers and what it refuses |
| 🎬 **[Collecting traces](collecting.md)** | you need traces — the three modes (`launch`, `command`, `gradle`), what the trace config must contain, callstack sampling and what it costs, and why repeats are merged rather than averaged |
| 🧊 **[ANRs](anr.md)** | the app stopped answering and the report came from a phone you do not have — reading it, pointing its frames at your files, and measuring the freeze when you can record it |
| 🏷️ **[Marking](mark.md)** | your project has no instrumentation and the report has nothing to attach findings to — `mark` writes the first markers from the platform's vocabulary, `--apply` / `--remove` |
| 🔎 **[Analysing](analysing.md)** | you have a trace and need a place in the code — `probe`, `names`, `domains`, and the slice-to-code map |
| 🔀 **[Comparing](compare.md)** | you have two sets of traces and need the difference — what appeared, what grew, and whether the repeats support calling it a change |
| 📏 **[Calibrating](calibrate.md)** | the shipped thresholds fire on everything, or on nothing — derive them from known-healthy runs instead, and why rank beats percentile |

## Understanding it

Why the answers can be trusted, and what the tool refuses to do.

| document | about |
|---|---|
| 🔒 **[Determinism](determinism.md)** | the pinned `trace_processor`, the synthetic fixture, what `doctor` actually checks, and where determinism ends |
| 📓 **[ANR field notes](anr-notes.md)** | what ten real ANR reports and one ANR made on purpose showed, the bugs only a real ANR found, and which rule of the reader came from where |
| 🤖 **[The agent layer](agent-layer.md)** | what `echolot init` installs, a private install git does not see, and `echolot uninit`, which takes it out; the plugin for Claude Code and Codex, why a CLI rather than an MCP server, why the loop lives in a subagent |
| 🛡️ **[Privacy](privacy.md)** | what echolot reads and writes on the machine and the phone, the two downloads and how each is checked, and that nothing is sent anywhere |
| 📜 **[Terms of use](terms.md)** | the licence that is the whole of the terms, no warranty, and what stays yours: the project, the phone, the traces and the agent's own traffic |

## Extending it

| document | about |
|---|---|
| ⚙️ **[Detectors](detectors.md)** | writing your own — the context views, why two duration columns are not a duplicate, self time versus total |
| 🪞 **[Reflect](reflect.md)** | the same kind of report, over an agent session: how the tool was used, where it got in the way |

## Maintaining it

| document | about |
|---|---|
| 📦 **[Publishing](publishing.md)** | cutting a release — the tag, Trusted Publishing, how the notes are grouped, checking artefacts locally |
| 🗺️ **[Planning](planning.md)** | where work is tracked — filing an issue, the four fields the roadmap board sorts by, when a spike comes first, and how a card reaches Done |

---

## Also shipped inside the package

Reference material the agent reads, under
`echolot/claude/skills/echolot/references/`:

| file | about |
|---|---|
| `report.md` | the Marker Report schema — the shape of `report.json` |
| `config.md` | the `echolot.yml` schema, field by field |
| `naming.md` | how ART names things, and what the detector masks match |
| `collect.md` | capturing a trace by hand, without `collect` — and what happens while a `collect` runs and when it fails |
