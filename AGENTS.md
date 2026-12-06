# Working on echolot as an agent

echolot reads Perfetto traces of Android apps and localises a performance
regression from the metric down to a place in the code. [README.md](README.md)
says what it does; this page says how a change to it is made here. The rules
behind each point are in [CONTRIBUTING.md](CONTRIBUTING.md): read it before
the first edit.

Rules for one part of the tree are in
[.github/instructions/](.github/instructions/): the docs, the workflows, the
detectors, the pages of `echolot ui` and the tests. Each file names the paths
it covers twice, with the same globs: in `applyTo` for Copilot and in `paths`
for Claude Code, which reads the file through its link in
[.claude/rules/](.claude/rules/). Both load the file whose paths match what
they open. Any other agent reads it before its first edit there.

A new rule is a new `<name>.instructions.md` with both lists and a link to it,
`.claude/rules/<name>.md`; `tests/test_agent_instructions.py` holds the lists
equal and every file linked.

[echolot/MAP.md](echolot/MAP.md) gives each module and package of
`echolot/` one line, grouped by what it does, and says where a change of
each common kind goes. Read it to find the module before you search the
tree.

## The machine you are on

When this page is read by GitHub's Copilot coding agent, the steps in
[.github/workflows/copilot-setup-steps.yml](.github/workflows/copilot-setup-steps.yml)
have already run: the package is installed with its `dev` extra, and the
pinned trace_processor is downloaded. The network past that is limited to a
firewall's allowlist.

There is no Android device, no `adb`, no app to build and no recorded trace,
other than the ones the tests make. `echolot/fixture.py` builds a synthetic
trace, and the tests read it and the traces they write themselves.

An issue says which kind it is by its label: `no-device` can be built from
the repository alone, `needs-device` cannot. Start only on a `no-device`
issue. On an issue that is `needs-device`, or has neither label, change no
files: say in the pull request that the issue needs a device and stop. The
`device` workflow unassigns Copilot from such an issue as well, and takes
`no-device` off an issue that has no **How to check it** section
([docs/planning.md](docs/planning.md#filing-an-issue)).

A `no-device` issue can still turn out to need a device, a real app or a
trace that is not in the repository or attached to the issue. Then say in the
pull request what is missing and stop. Do not write findings about a trace
that was never opened, and do not change a detector without running it.

An issue asks for one change, and its **How to check it** names the test
([docs/planning.md](docs/planning.md#filing-an-issue)). When an issue asks
for several changes anyway, build the first one and list the rest under
"Notes for reviewers". When it leaves a choice open ("or", "e.g."), pick the
simplest option, say which in the notes, and build it. A `no-device` issue
does not end in a pull request with no change and no test run.

## Checks

```bash
scripts/check.sh            # every check a pull request runs on CI
scripts/check.sh tests lint # the sections named; --list prints them all
```

Run it yourself before saying a change works, and report the summary line it
prints. In Copilot's sandbox everything it needs is installed. On another
machine, a section whose tool is missing fails with the command that installs
it. CI also fails a pull request when fewer than 80% of the lines it changed
ran under a test: that is the `coverage` section.

## What a change carries

- **A check.** A change of behaviour gets one in `echolot/selftest.py`:
  `@check` when it reads a trace through trace_processor, `@logic` when it
  holds the CLI's own logic. `doctor` runs the checks on users' machines.
- **A detector** takes more than a `.sql` file. The checklist is in
  [docs/detectors.md](docs/detectors.md#adding-a-detector).
- **Docs.** An English page under `docs/` and its translation under
  `docs/ru/` change in the same commit, with the same headings, tables and
  code blocks. A new page also goes into `docs/README.md` and the nav in
  `mkdocs.yml`. `tests/test_docs.py` and `tests/test_docs_site.py` hold both.
- **Words of the pages.** A sentence that `echolot ui` writes goes into
  `echolot/pages/locales/en.json` and every other catalog there.
- **Comments and docstrings** say what holds now. The story of a bug goes in
  the commit message. No count of things that will be added to, such as the
  detectors that ship: it goes stale with the next one.
- **Neutral names.** Examples, fixtures and tests use made-up apps and
  classes (`com.example.app`, `StoreRepository`). Never the name of a real
  project, its classes, its logs or a device's serial number.

## Pull requests

The base is `main`. The title opens with the kind of change, `feat:`, `fix:`,
`docs:`, `test:`, `refactor:`, `ci:`, `build:` or `chore:`, or with a scope
alone, `report: …`. Fill in every section of
[the template](.github/pull_request_template.md), including **LLM assistance**:
the tool, the model, the effort and what the model wrote. Leave the last box
of that section for the person who answers for the change: it says they read
the diff and ran the checks themselves.
