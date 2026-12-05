#!/usr/bin/env python3
"""What the workflows leave open, held here as well as by zizmor in CI.

.github/workflows/workflowlint.yml runs zizmor over the workflows and the
root action.yml, and any finding fails it. That run happens only on GitHub,
only when a workflow changes, and only with zizmor installed. The rules it
enforces that a reader of this repository would want to see written down are
read out of the files here instead: no checkout leaves the job's token
behind, the zizmor step stays one that reports to the diff and writes
nothing, and no workflow runs on a trigger it would flag.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
FILES = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
LINT = WORKFLOWS / "workflowlint.yml"
ZIZMOR = "zizmorcore/zizmor-action@"


def _load(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _steps(path: Path):
    """Every step of every job of a workflow, or of the composite action."""
    doc = _load(path)
    if "runs" in doc:
        yield from doc["runs"].get("steps", [])
    for job in doc.get("jobs", {}).values():
        yield from job.get("steps", [])


def _zizmor() -> tuple[list[dict], dict]:
    steps = _load(LINT)["jobs"]["workflowlint"]["steps"]
    found = [s for s in steps if s.get("uses", "").startswith(ZIZMOR)]
    assert len(found) == 1, f"workflowlint.yml runs zizmor {len(found)} times"
    return steps, found[0]


def test_no_checkout_leaves_the_token_in_git_config():
    """`persist-credentials` defaults to true: the token stays for every later step.

    Nothing in any job pushes, fetches or tags with git after its checkout —
    the release is made with `gh` and its own token — so no job needs it.
    """
    checkouts = [(path.name, step.get("with") or {})
                 for path in [*FILES, ROOT / "action.yml"]
                 for step in _steps(path)
                 if step.get("uses", "").startswith("actions/checkout@")]
    assert checkouts, "no actions/checkout found: the files moved"
    kept = [name for name, given in checkouts if given.get("persist-credentials") is not False]
    assert kept == [], f"a checkout without `persist-credentials: false` in {kept}"


def test_zizmor_runs_after_actionlint_and_fails_on_any_finding():
    steps, step = _zizmor()
    names = [s.get("name") for s in steps]
    assert names.index("actionlint") < steps.index(step), "zizmor comes after actionlint"
    assert re.fullmatch(r"zizmorcore/zizmor-action@[0-9a-f]{40}", step["uses"]), (
        "the action is pinned by commit, so dependabot moves it and nobody else")
    given = step["with"]
    assert set(given["inputs"].split()) == {".github/workflows", "action.yml"}
    assert given["config"] == ".github/zizmor.yml"
    # The default persona, every severity and confidence, the online audits on:
    # nothing narrows what fails the job.
    for narrowing in ("persona", "min-severity", "min-confidence", "online-audits", "version"):
        assert narrowing not in given, f"`{narrowing}:` narrows what zizmor reports"
    assert given["token"] == "${{ github.token }}"


def test_zizmor_reports_to_the_diff_and_writes_nothing():
    """Annotations rather than SARIF: no `security-events: write`, and a fork's pull request works."""
    steps, step = _zizmor()
    assert step["with"]["advanced-security"] is False
    assert step["with"]["annotations"] is True
    assert not any("upload-sarif" in s.get("uses", "") for s in steps)
    workflow = _load(LINT)
    assert workflow["permissions"] == {"contents": "read"}
    assert "permissions" not in workflow["jobs"]["workflowlint"]


def test_every_file_zizmor_reads_starts_a_run():
    """The workflow runs only on the paths it names, so each of zizmor's inputs has to be one."""
    on = _load(LINT)[True]   # PyYAML reads the key `on` as True.
    want = {".github/workflows/*.yml", ".github/workflows/*.yaml", "action.yml",
            ".github/zizmor.yml"}
    for event in ("pull_request", "push"):
        assert set(on[event]["paths"]) == want, event
    assert (ROOT / ".github" / "zizmor.yml").is_file()


def test_no_workflow_runs_on_a_trigger_that_hands_a_pull_request_a_writing_token():
    """Two triggers run with a token that can write, on a pull request anyone can open.

    `pull_request_target` is one: labels.yml ran on it, its one use here,
    with a zizmor ignore beside it. From 2 December 2026 GitHub blocks it in
    a public repository unless an Actions policy in its settings allows it,
    and this repository has none, so the labels that group a release's notes
    are set by publish.yml on the tag push instead (#1117). `workflow_run`
    is the other one zizmor's `dangerous-triggers` audit flags. Neither is
    here, and nothing sets a zizmor finding aside.
    """
    for path in FILES:
        on = _load(path)[True]   # PyYAML reads the key `on` as True.
        events = {on} if isinstance(on, str) else set(on)
        assert not events & {"pull_request_target", "workflow_run"}, path.name
    ignored = [path.name for path in [*FILES, ROOT / "action.yml"]
               if "zizmor: ignore" in path.read_text(encoding="utf-8")]
    assert ignored == [], f"a finding set aside in {ignored}"


def test_the_package_job_runs_every_check_against_the_installed_artefacts():
    """`doctor` alone runs only the checks that read a trace here (#491).

    The checks of the CLI's own logic read what `[tool.setuptools.package-data]`
    decides — the layer, the guide, the pages' styles, scripts and fonts — and
    pytest runs them on an editable install, where the checkout answers for a
    pattern the build left out. The `package` job is the one place they run
    against the wheel and the sdist as built, so its doctor is `--full` (#1136).
    The job runs scripts/check_package.sh, which scripts/check.sh runs too.
    """
    steps = _load(WORKFLOWS / "checks.yml")["jobs"]["package"]["steps"]
    runs = [step["run"] for step in steps if "run" in step]
    assert runs == ["bash scripts/check_package.sh"], runs
    script = (ROOT / "scripts" / "check_package.sh").read_text(encoding="utf-8")
    doctors = re.findall(r'"\$venv/bin/echolot" doctor[^)\n]*', script)
    assert doctors == ['"$venv/bin/echolot" doctor -q --full '], doctors
