---
applyTo: "echolot/sql/**/*.sql"
paths:
  - "echolot/sql/**/*.sql"
---

# Detectors

A detector takes more than a `.sql` file. Before the first edit, read the
checklist in
[docs/detectors.md](../../docs/detectors.md#adding-a-detector). Several tests
fail until each point of it is done.

- `echolot/fixture.py` plants a problem that the detector finds. If the
  fixture cannot hold one, the detector goes into `SILENT_ON_FIXTURE` in
  `echolot/selftest.py`, with the reason.
- `selftest.py` has `@check`s that pin what the detector finds and what it
  must not find.
- The header has `@intervals`, the three `@plain_*` texts, every `@param`
  with its unit and a `@column` line for each column. The first query ends
  in `LIMIT n`.
- `echolot/plain.py` has a `FOUND` sentence for the detector, and it says
  whether the detector's rows count as main-thread time.
- `python docs/assets/render.py` writes the README sample and redraws the
  table. `echolot/claude/skills/echolot/references/report-detectors.md` gets the
  detector by hand.
- A change to the semantics of an existing detector is described in the pull
  request. A detector that was not run against a trace is not changed: the
  tests' fixture counts as one.
