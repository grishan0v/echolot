#!/usr/bin/env python3
"""The coverage of the lines a pull request changed, as checks.yml asks for it.

A step of the `selfchecks` job runs diff-cover over the coverage.xml that the
step before it wrote, puts a warning on each changed line no test ran, and
fails the pull request when fewer than 80% of those lines ran. It runs only
on GitHub, only on a pull request and only on one leg, and when it is set up
wrong it says nothing rather than failing: a condition that never holds skips
it, and a checkout one commit deep leaves it no base to compare with. So the
conditions are read out of the workflow and evaluated here, for every event
and Python version the matrix runs, and what the step is given is read the
same way.

The step's script is then run as it stands, with the real diff-cover, against
a repository made for each test: a gate at the wrong number, or a script that
stops at diff-cover's failure before it writes the summary, shows up only
when the script runs.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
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

# The share of a pull request's changed lines that must have run.
GATE = 80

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


def test_the_step_annotates_summarises_and_gates():
    """Warnings on the diff, the whole list in the job summary, and the gate.

    `--minimum-change` would let a change shorter than some number of lines
    through at any coverage, a short change none of whose lines ran among
    them, so nothing narrows the gate.
    """
    run = _step()["run"]
    formats = re.search(r'--format "([^"]+)"', run)
    assert formats, "the step no longer passes --format"
    kinds = dict(item.split(":", 1) for item in formats.group(1).split(","))
    assert kinds["github-annotations"] == "warning"
    assert f'cat "{kinds["markdown"]}" >> "$GITHUB_STEP_SUMMARY"' in run
    assert re.findall(r"--fail-under=(\S+)", run) == [str(GATE)]
    assert "--minimum-change" not in run


# Running the step. The 3.10 leg installs the dev extra without diff-cover,
# whose version 11 asks for 3.11; anywhere else, missing it is a broken
# install, not a reason to skip.
needs_diff_cover = pytest.mark.skipif(
    sys.version_info < (3, 11) or shutil.which("bash") is None,
    reason="diff-cover needs Python 3.11 or newer, and the step needs bash")


def _git(repo: Path, env: dict[str, str], *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t",
         "-c", "commit.gpgsign=false", *args],
        cwd=repo, env=env, check=True, capture_output=True, text=True)


def _branch(tmp_path: Path, env: dict[str, str], changed: int, unrun: int) -> Path:
    """A repository whose HEAD adds `changed` lines to pkg/mod.py on top of
    `origin/main`, and a coverage.xml in which the last `unrun` of them have
    no hits.

    The coverage.xml is written the way coverage.py writes one for
    `--cov=echolot`: a source directory, and each file's name relative to it.
    A line of the base no test ran is in it too, and must not count: the gate
    reads only the lines the branch changed. With `changed` at 0 the branch
    changes the README alone, which coverage does not measure.
    """
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    base = ["def first():", "    return 1"]
    (repo / "pkg" / "mod.py").write_text("\n".join(base) + "\n", encoding="utf-8")
    (repo / "README.md").write_text("# app\n", encoding="utf-8")
    _git(repo, env, "init", "-q")
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "-m", "base")
    _git(repo, env, "update-ref", "refs/remotes/origin/main", "HEAD")

    added = [f"VALUE_{i} = {i}" for i in range(changed)]
    (repo / "pkg" / "mod.py").write_text("\n".join(base + added) + "\n", encoding="utf-8")
    if not changed:
        (repo / "README.md").write_text("# app\n\nMore.\n", encoding="utf-8")
    _git(repo, env, "commit", "-q", "-am", "branch")

    hits = {1: 1, 2: 0}
    hits.update({len(base) + 1 + i: int(i < changed - unrun) for i in range(changed)})
    lines = "".join(f'<line number="{n}" hits="{h}"/>' for n, h in hits.items())
    (repo / "coverage.xml").write_text(
        '<?xml version="1.0" ?><coverage version="7.13.0">'
        f'<sources><source>{repo / "pkg"}</source></sources>'
        '<packages><package name="."><classes><class name="mod.py" filename="mod.py">'
        f'<lines>{lines}</lines></class></classes></package></packages></coverage>',
        encoding="utf-8")
    return repo


def _run_step(tmp_path: Path, changed: int, unrun: int):
    """The step's script, run by `bash -e` as GitHub runs a `run:` block,
    with what the runner and the step's `env:` give it. Returns the finished
    process and the job summary, which already holds what the step before
    wrote to it."""
    xdg = tmp_path / "xdg"
    xdg.mkdir()
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "XDG_CONFIG_HOME": str(xdg)}
    repo = _branch(tmp_path, env, changed, unrun)

    found = shutil.which("diff-cover", path=os.pathsep.join(
        [str(Path(sys.executable).parent), os.environ.get("PATH", "")]))
    assert found, "diff-cover is not installed: pip install -e '.[dev]'"
    script = tmp_path / "step.sh"
    script.write_text(_step()["run"], encoding="utf-8")
    runner_temp = tmp_path / "runner"
    runner_temp.mkdir()
    summary = tmp_path / "summary.md"
    summary.write_text("### Coverage\n\n", encoding="utf-8")
    env.update({
        "PATH": os.pathsep.join([str(Path(found).parent), env.get("PATH", "")]),
        "BASE_REF": "main",
        "RUNNER_TEMP": str(runner_temp),
        "GITHUB_STEP_SUMMARY": str(summary),
    })
    done = subprocess.run(["bash", "-e", str(script)], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=120)
    return done, summary.read_text(encoding="utf-8")


@needs_diff_cover
@pytest.mark.parametrize("changed, unrun, passes", [
    (5, 1, True),   # 80%: at the gate
    (4, 1, False),  # 75%: one unrun line in four
])
def test_the_gate_holds_at_80_and_the_summary_is_written_either_way(
        tmp_path, changed, unrun, passes):
    done, summary = _run_step(tmp_path, changed, unrun)
    output = done.stdout + done.stderr
    assert done.returncode == (0 if passes else 1), output

    # The unrun line is marked where it was written, and only that line.
    last = 2 + changed
    marks = re.findall(r"^::warning file=([^,]+),line=(\d+)", done.stdout, re.M)
    assert marks == [("pkg/mod.py", str(last))], output

    # The summary is appended, not written over, and it is there when the
    # step fails: that is when the list of unrun lines is wanted.
    assert summary.startswith("### Coverage\n"), summary
    assert "# Diff Coverage" in summary
    assert f"Missing lines {last}" in summary
    assert f"**Coverage**: {100 * (changed - unrun) // changed}%" in summary

    errors = re.findall(r"^::error title=([^:]+)::(.*)$", done.stdout, re.M)
    if passes:
        assert errors == [], output
    else:
        assert len(errors) == 1, output
        assert f"Fewer than {GATE}% of the lines this pull request changed" in errors[0][1]
        assert "# pragma: no cover" in errors[0][1]


@needs_diff_cover
def test_a_change_with_no_measured_line_passes(tmp_path):
    """A pull request that changes no line coverage measures — docs, the
    workflows, the tests — has nothing to hold to the gate, and passes."""
    done, summary = _run_step(tmp_path, changed=0, unrun=0)
    assert done.returncode == 0, done.stdout + done.stderr
    assert "::warning" not in done.stdout and "::error" not in done.stdout
    assert "No lines with coverage information in this diff." in summary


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
