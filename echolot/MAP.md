# A map of the package

[AGENTS](../AGENTS.md) · [Contributing](../CONTRIBUTING.md)

The modules of `echolot/` sit side by side in one folder, with a handful of
packages beside them. This page groups them by what they do, one line each,
so that the module a change belongs in can be found without opening the
others. Each line is close to the first line of the module's docstring;
the docstring has the rest. `tests/test_code_map.py` fails when a module or
a package is missing here, or when a line names one that is gone.

## Where a change of each kind goes

| Change | Where | How |
|---|---|---|
| A detector | `sql/detectors/<id>.sql` | [docs/detectors.md](../docs/detectors.md#adding-a-detector), [the rules for it](../.github/instructions/detectors.instructions.md) |
| A command or a flag | `build_parser()` and its `cmd_<verb>` in [main.py](main.py); a value its help states, in [flags.py](flags.py) | the command's page under `docs/` and its translation ([CONTRIBUTING.md](../CONTRIBUTING.md#the-documentation-site)) |
| A sentence a page writes | `pages/locales/en.json` and every other catalog there | [CONTRIBUTING.md](../CONTRIBUTING.md#the-words-of-the-pages), [the rules for pages](../.github/instructions/pages.instructions.md) |
| A check `doctor` runs | `@check` or `@logic` in [selftest.py](selftest.py) | [CONTRIBUTING.md](../CONTRIBUTING.md#working-on-the-tool), [docs/determinism.md](../docs/determinism.md#doctor) |
| A key of `echolot.yml` | [config.py](config.py) | the agent's reference, [claude/skills/echolot/references/config.md](claude/skills/echolot/references/config.md) |
| What `init` installs | the template in [claude/](claude/), installed by [layer.py](layer.py) | [docs/agent-layer.md](../docs/agent-layer.md) |

A module's tests are often `tests/test_<module>*.py`, but not always: a test
is named for the behaviour it holds. `grep -rlw <module> tests/` finds the
rest.

## The CLI and its commands

- [`__init__.py`](__init__.py) — the package and its version.
- [`__main__.py`](__main__.py) — `python -m echolot`, the same CLI as the `echolot` script.
- [`main.py`](main.py) — every command: `build_parser()` declares them, and a `cmd_<verb>` function runs each.
- [`flags.py`](flags.py) — the values a flag's help states, apart from the modules that use them.
- [`project.py`](project.py) — which project a run works on, decided once before the command starts.
- [`state.py`](state.py) — where a project stands with echolot, and what to do next (`echolot status`).
- [`explain.py`](explain.py) — `echolot explain`: one detector in words, with the values it runs on here.
- [`recorder.py`](recorder.py) — the flight recorder: one line per CLI invocation.
- [`journal.py`](journal.py) — `.echolot/out/history.jsonl`: one line per run of `analyze` and per answer.

## Recording on a device

- [`runner.py`](runner.py) — trace collection: N repeats of one scenario on a device.
- [`recording.py`](recording.py) — how a set was recorded, carried into its report.
- [`stabilize.py`](stabilize.py) — the device's state around a set: cooled before each repeat, held still while they run.
- [`screen.py`](screen.py) — the phone's screen, on and unlocked before a launch.
- [`power.py`](power.py) — the phone's power, before a set and between its repeats.
- [`installed.py`](installed.py) — what the phone has installed of a package, and whether that build can be traced.
- [`leftovers.py`](leftovers.py) — what a recording that failed or was stopped left behind, and its removal.
- [`benchmodes.py`](benchmodes.py) — how a startup macrobenchmark opens and compiles the app, read from its code.
- [`composenames.py`](composenames.py) — a Compose app's composable names, switched on for a set of cold starts.
- [`testresults.py`](testresults.py) — what the tests of a connected test task did, from its JUnit XML.

## Reading a trace

- [`sql/`](sql/) — the PerfettoSQL echolot runs: the window, the context views, the environment, and one file per detector in `sql/detectors/`.
- [`tp.py`](tp.py) — a wrapper over Perfetto Trace Processor, and the parser of the `.sql` detectors.
- [`tpshell.py`](tpshell.py) — trace_processor_shell, started here and asked every 10 ms.
- [`orphans.py`](orphans.py) — keeping trace_processor from outliving echolot.
- [`trace_cache.py`](trace_cache.py) — each trace's own report, kept on disk, so that a trace read again runs no SQL.
- [`parallel.py`](parallel.py) — reading the traces of a set side by side.
- [`sets.py`](sets.py) — a directory named to `analyze` or `calibrate`, read as the one set in it.
- [`needs.py`](needs.py) — what a detector reads, and whether the trace holds it.
- [`sqllint.py`](sqllint.py) — static guardrails over the shipped PerfettoSQL, read without a trace.
- [`analyze.py`](analyze.py) — the analysis engine: a trace and a config in, a Marker Report out.
- [`launch.py`](launch.py) — the window of a launch scenario, taken from the trace and not from anchors.
- [`anchors.py`](anchors.py) — whether the code still writes the names a scenario's window is cut by.
- [`critical.py`](critical.py) — what the end of the window waited for: its critical path.
- [`stacks.py`](stacks.py) — what ran in a blind spot, from the callstack samples that fell there.
- [`mapping.py`](mapping.py) — the build's R8 mapping, for the frames callstack samples bring back.
- [`names.py`](names.py) — one name for one thing: the numbers the runtime chose, folded once.
- [`anr.py`](anr.py) — the ANR report from the field, read the way the Marker Report reads a trace.

## Comparison and statistics

- [`compare.py`](compare.py) — `echolot compare`: the delta between two Marker Reports.
- [`stats.py`](stats.py) — what two sets of runs say about a move, and how small a move they can see.
- [`noise.py`](noise.py) — how many rows hold with nothing changed: a set split against itself.
- [`drift.py`](drift.py) — whether a set's runs drift from the first to the last.
- [`moves.py`](moves.py) — a comparison in plain words, for someone who has just changed their code.
- [`merge.py`](merge.py) — rows merged across repeats: one row per name, from every run that measured it.

## Reports

- [`report.py`](report.py) — the Marker Report: what the agent sees instead of the trace.
- [`render.py`](render.py) — the report written out: Markdown for a person, JSON for the agent.
- [`plain.py`](plain.py) — a report in plain words, for someone who has never opened a trace.
- [`place.py`](place.py) — from a row of the report to a line in the checkout.
- [`timeline.py`](timeline.py) — where a report's findings are on the timeline, and the links that open them in Perfetto UI.

## `echolot ui` and what its buttons run

- [`pages/`](pages/) — the HTML pages for a person: the report and what comes after it, the pieces they are made of (`kit.py`, `base.css`), and the catalogs of their words (`locales/`).
- [`ui.py`](ui.py) — `echolot ui`: the local server that shows whether the setup is ready, checks the app and opens the reports.
- [`ready.py`](ready.py) — what `echolot ui` reads before it draws a page: readiness, the next step, the settings and the reports.
- [`check.py`](check.py) — Check the app: what one press of the button runs, and how a run is read back from its files.
- [`dig.py`](dig.py) — Dig deeper: the person's own agent, started without a window on the checks they ticked.
- [`dig_codex.py`](dig_codex.py) — Dig deeper with Codex: the second client of the launcher in `dig.py`.
- [`job.py`](job.py) — commands run one after another as a process of their own, for a page to start and to watch.
- [`project_setup.py`](project_setup.py) — Set it up: the first `echolot.yml` and what `echolot init` installs, at one press.
- [`time_limit.py`](time_limit.py) — the time limit set or changed from the page: the `budget_ms` line of `echolot.yml`.
- [`own_launch.py`](own_launch.py) — a config whose macrobenchmark cannot run here, rewritten to echolot's own launches.
- [`elsewhere.py`](elsewhere.py) — recordings made elsewhere, read from `echolot ui`.
- [`local_device.py`](local_device.py) — the device picked on the start page, written as `runner.device` in `local.yml`.
- [`scan_cache.py`](scan_cache.py) — what `scan` read of a repository, kept between two pages.
- [`app_icon.py`](app_icon.py) — the app's icon, read once at setup from the app module's sources and written beside the reports.

## The project: scan, config and setup

- [`scan.py`](scan.py) — what the repository says about itself, before anybody reads it by hand (`echolot scan`).
- [`config.py`](config.py) — loading and access for `echolot.yml`.
- [`domains.py`](domains.py) — the slice-to-code map, built from the sources.
- [`mark.py`](mark.py) — `echolot mark`: where the first temporary markers go, and putting them there.
- [`uninit.py`](uninit.py) — `echolot uninit`: what echolot put into a project, taken out again.
- [`exclude.py`](exclude.py) — a private install: what `init --private` writes, kept out of git's sight.
- [`ignore.py`](ignore.py) — what echolot leaves in a project that must not reach the history.

## The agent layer

- [`claude/`](claude/) — the `.claude/` template `echolot init` installs: the skill, its commands, the perf-hunter agent and its settings.
- [`guide/`](guide/) — the pages `echolot guide` prints, for clients with no skills to install.
- [`reflect/`](reflect/) — `echolot reflect`: the Marker Report over an agent session, one reader per client.
- [`layer.py`](layer.py) — the `.claude/` layer: what `echolot init` installs, and whether it is current.
- [`hosts.py`](hosts.py) — which agent reads what, and the stub that points it at `echolot guide`.
- [`plugin.py`](plugin.py) — the plugin echolot carries, and its copy in Cursor.
- [`codex.py`](codex.py) — Codex in a project: the rule that lets echolot out of its sandbox, and the copies its /import leaves.
- [`sandbox.py`](sandbox.py) — when an agent's sandbox is what stopped echolot, and how to say so.
- [`hook.py`](hook.py) — `echolot hook <event>`: a step against the hunt's protocol, refused as it is taken.
- [`hunt.py`](hunt.py) — the open investigation: which question the traces on disk are about.
- [`verdict.py`](verdict.py) — the structured verdict a hunt can close with.

## The self-check and the synthetic traces

- [`selftest.py`](selftest.py) — the self-check: `@check` reads a trace and `doctor` runs it, `@logic` holds the CLI's own logic.
- [`fixture.py`](fixture.py) — the generator of a synthetic Perfetto trace whose answers are known in advance.
- [`demo.py`](demo.py) — a trace that reads like an app: the one the docs' sample report is rendered from.

## Shared helpers

- [`atomic.py`](atomic.py) — files written whole or not at all.
- [`files.py`](files.py) — one reader for each file echolot writes and reads back.
- [`table.py`](table.py) — one markdown table, for everything that prints one.
- [`words.py`](words.py) — how a value reads: number checks, counts in words, and the `Said` sentences the pages translate.
- [`when.py`](when.py) — time, said the way a person reads it.
