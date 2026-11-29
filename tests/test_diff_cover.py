#!/usr/bin/env python3
"""The coverage of the lines a pull request changed, as checks.yml asks for it.

A step of the `selfchecks` job runs diff-cover over the coverage.xml that the
step before it wrote, and puts a warning on each changed line no test ran.
It runs only on GitHub, only on a pull request and only on one leg, and when
it is set up wrong it says nothing rather than failing: a condition that never
holds skips it, and a checkout one commit deep leaves it no base to compare
with. So the conditions are read out of the workflow and evaluated here, for
every event and Python version the matrix runs, and what the step is given is
read the same way.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"

# The leg that measures coverage.xml, and so the one leg diff-cover can read.
LEG = "3.14"
VERSIONS = ["3.10", "3.11", "3.12", "3.13", "3.14"]
EVENTS = ["pull_request", "push"]

# What the expressions below read, and the name each is given in Python.
CONTEXT = {
    "github.event_name": "event",
    "matrix.python": "python",
    "hashFiles('coverage.xml')": "coverage",
    "cancelled()": "cancelled",
    "always()": "always",
}
ALLOWED = (ast.Expression, ast.BoolOp, ast.UnaryOp, ast.Compare, ast.Constant,
           ast.Name, ast.Load, ast.And, ast.Or, ast.Not, ast.Eq, ast.NotEq)


def _evaluate(expression, **values):
    """A workflow expression, worked out for one event, leg and state.

    `&&` and `||` return an operand, not a boolean, the way Python's `and`
    and `or` do, and both treat 0 and '' as false — which is the whole reason
    `fetch-depth` is worth evaluating rather than reading.
    """
    text = str(expression).strip()
    if text.startswith("${{"):
        assert text.endswith("}}"), expression
        text = text[3:-2]
    for name, python in CONTEXT.items():
        text = text.replace(name, python)
    text = re.sub(r"!(?!=)", " not ", text).replace("&&", " and ").replace("||", " or ")
    tree = ast.parse(text.strip(), mode="eval")
    for node in ast.walk(tree):
        assert isinstance(node, ALLOWED), (
            f"{expression!r} uses {type(node).__name__}, which this test cannot evaluate")
        if isinstance(node, ast.Name):
            assert node.id in values, f"{expression!r} reads {node.id}, which this test does not set"
    return eval(compile(tree, "<expression>", "eval"), {"__builtins__": {}}, values)


def _steps() -> list[dict]:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]["selfchecks"]["steps"]


def _index(what: str) -> int:
    found = [i for i, step in enumerate(_steps()) if what in step.get("run", "")]
    assert len(found) == 1, f"{len(found)} steps of selfchecks run {what!r}, not one"
    return found[0]


def _step() -> dict:
    return _steps()[_index("diff-cover coverage.xml")]


def _runs(event, python, cancelled=False, coverage="0d1e"):
    return bool(_evaluate(_step()["if"], event=event, python=python,
                          cancelled=cancelled, coverage=coverage))


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("python", VERSIONS)
def test_the_step_runs_on_a_pull_request_s_coverage_leg_only(event, python):
    want = event == "pull_request" and python == LEG
    assert _runs(event, python) == want
    assert not _runs(event, python, cancelled=True), "a cancelled run has nothing to annotate"
    assert not _runs(event, python, coverage=""), "with no coverage.xml there is nothing to read"


@pytest.mark.parametrize("event", EVENTS)
@pytest.mark.parametrize("python", VERSIONS)
def test_the_checkout_brings_the_base_wherever_the_step_runs(event, python):
    """The whole history where the step runs, one commit everywhere else.

    diff-cover asks git for the commit the pull request shares with its
    base; a checkout one commit deep has no `origin/main` to ask about, and
    the step would fail on every pull request instead of annotating it.
    """
    checkout = next(step for step in _steps()
                    if step.get("uses", "").startswith("actions/checkout@"))
    depth = _evaluate(checkout.get("with", {}).get("fetch-depth", 1), event=event, python=python)
    assert depth == (0 if _runs(event, python) else 1)


def test_the_step_comes_after_the_one_that_writes_coverage_xml():
    writer = _steps()[_index("coverage xml")]
    assert _index("coverage xml") < _index("diff-cover coverage.xml")
    for event in EVENTS:
        for python in VERSIONS:
            if _runs(event, python):
                assert _evaluate(writer["if"], python=python, always=True), (
                    f"diff-cover runs on {python} and coverage.xml is not written there")


def test_the_base_branch_comes_in_through_env():
    step = _step()
    assert step["env"] == {"BASE_REF": "${{ github.base_ref }}"}
    assert "${{" not in step["run"], "an expression inside the script"
    assert '--compare-branch="origin/$BASE_REF"' in step["run"]


def test_the_step_annotates_and_does_not_fail_yet():
    """Stage one of #1059: warnings on the diff and a summary, no gate.

    When the gate comes, `--fail-under` is the assertion here to change.
    """
    run = _step()["run"]
    formats = re.search(r'--format "([^"]+)"', run)
    assert formats, "the step no longer passes --format"
    kinds = dict(item.split(":", 1) for item in formats.group(1).split(","))
    assert kinds["github-annotations"] == "warning"
    assert f'cat "{kinds["markdown"]}" >> "$GITHUB_STEP_SUMMARY"' in run
    assert "--fail-under" not in run


def test_the_dev_extra_carries_diff_cover_where_it_installs():
    """The leg that runs it gets it from `.[dev]`; the 3.10 leg installs without it.

    Read out of the text rather than through `tomllib`, which 3.10 lacks.
    diff-cover 11 asks for Python 3.11, and the 3.10 leg installs the same
    extra, so without the marker that leg's install fails before pytest.
    """
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    dev = re.search(r"^dev = \[(.*?)\]", text, re.S | re.M)
    assert dev, "pyproject.toml: no dev extra found"
    specs = [Requirement(spec) for spec in re.findall(r'"([^"]+)"', dev.group(1))]
    found = [req for req in specs if req.name == "diff-cover"]
    assert len(found) == 1, "the dev extra does not carry diff-cover"
    req = found[0]
    assert req.specifier.contains("11.0.5") and not req.specifier.contains("10.2.0")
    assert req.marker is not None
    assert req.marker.evaluate({"python_version": LEG})
    assert not req.marker.evaluate({"python_version": "3.10"})
