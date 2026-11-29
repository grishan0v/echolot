#!/usr/bin/env python3
"""What the workflows leave open, held here as well as by zizmor in CI.

.github/workflows/workflowlint.yml runs zizmor over the workflows and the
root action.yml, and any finding fails it. That run happens only on GitHub,
only when a workflow changes, and only with zizmor installed. The rules it
enforces that a reader of this repository would want to see written down are
read out of the files here instead: no checkout leaves the job's token
behind, the zizmor step stays one that reports to the diff and writes
nothing, and the one trigger it would flag keeps the reason it is allowed.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
FILES = sorted([*WORKFLOWS.glob("*.yml"), *WORKFLOWS.glob("*.yaml")])
LINT = WORKFLOWS / "workflowlint.yml"
LABELS = WORKFLOWS / "labels.yml"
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


def test_the_one_pull_request_target_says_why_it_is_allowed():
    """zizmor flags the trigger itself; labels.yml is safe for the reason its header gives.

    tests/test_release_notes.py holds the job to that reason. Here the ignore
    has to sit on the trigger, name the one audit it silences and say why.
    """
    text = LABELS.read_text(encoding="utf-8")
    line = next(line for line in text.splitlines() if "pull_request_target:" in line
                and not line.lstrip().startswith("#"))
    ignored = re.search(r"# zizmor: ignore\[([\w,-]+)\] *(.*)$", line)
    assert ignored, "the trigger carries no `# zizmor: ignore[...]`"
    assert ignored.group(1) == "dangerous-triggers"
    assert "header" in ignored.group(2), "the ignore points at the header that explains it"
    assert "That is safe only while nothing here checks out" in text
    others = [path.name for path in FILES if path != LABELS
              and "zizmor: ignore" in path.read_text(encoding="utf-8")]
    assert others == [], f"another finding set aside in {others}"
