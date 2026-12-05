---
applyTo: "tests/**/*.py"
---

# Tests

- No test needs a device, `adb` or a recorded app. `echolot/fixture.py`
  builds a synthetic trace, and `echolot/demo.py` writes a set of them
  ([docs/determinism.md](../../docs/determinism.md#the-synthetic-fixture)).
- Use made-up names in fixtures and expectations, such as `com.example.app`
  and `StoreRepository`. Never use a real project's names, its classes, its
  logs or a device's serial number.
- A test that runs a command through `main.main` wraps the call in
  `recorder.isolated()`. Otherwise the facts the command records leak into
  the run that hosts the test.
- `tests/conftest.py` runs git with no global or system config and a fixed
  identity. A test that needs a git setting sets it itself, in the
  repository it made or with `git -c`, and never relies on the machine's.
- A check of behaviour that `doctor` should also run belongs in
  `echolot/selftest.py`: `@check` when it reads a trace, `@logic` when it
  does not. pytest runs those too.
- CI fails a pull request when fewer than 80% of its changed lines ran under
  a test. To see those lines:
  `pytest -n auto --cov=echolot --cov-report=xml && diff-cover coverage.xml --compare-branch=origin/main`.
