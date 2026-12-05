"""scripts/check.sh runs what CI runs, and the agent's sandbox has what it needs.

The script is how a change is checked before it is pushed, by a person or by
the Copilot coding agent, whose sandbox copilot-setup-steps.yml prepares. A
workflow that changes a command, a threshold or a tool's version without the
script would leave it checking something CI no longer asks, and passing.
Each check here reads one thing out of a workflow and finds the same thing in
the script, the tools file or the setup steps.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "check.sh"
TOOLS = ROOT / "scripts" / "check-tools.txt"
WORKFLOWS = ROOT / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def _steps(name: str, job: str) -> list[dict]:
    return _load(name)["jobs"][job]["steps"]


def _script() -> str:
    return SCRIPT.read_text(encoding="utf-8")


def _section(name: str) -> str:
    found = re.search(rf"^section_{name}\(\) \{{\n(.*?)^\}}", _script(), re.M | re.S)
    assert found, f"scripts/check.sh has no section_{name}"
    return found.group(1)


def _setup() -> list[dict]:
    return _steps("copilot-setup-steps.yml", "copilot-setup-steps")


def _pins() -> dict[str, str]:
    lines = TOOLS.read_text(encoding="utf-8").splitlines()
    wanted = [line.strip() for line in lines if line.strip() and not line.startswith("#")]
    return {name: version or None
            for name, _, version in (line.partition("==") for line in wanted)}


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True,
                          timeout=60)


@pytest.mark.skipif(shutil.which("bash") is None, reason="no bash")
def test_it_lists_its_sections_and_refuses_one_it_does_not_have():
    listed = _run("--list")
    assert listed.returncode == 0, listed.stderr
    names = listed.stdout.split()
    assert names == re.search(r"^SECTIONS=\((.*)\)$", _script(), re.M).group(1).split()
    for name in names:
        _section(name)
    refused = _run("nothing")
    assert refused.returncode == 2 and "no section nothing" in refused.stderr


def test_the_tests_lint_and_coverage_are_the_ones_a_pull_request_runs():
    runs = {step.get("name"): step.get("run", "") for step in _steps("checks.yml", "selfchecks")}
    assert runs["pytest"].startswith("pytest -q -n auto --cov=echolot")
    assert "pytest -q -n auto --cov=echolot" in _section("tests")
    assert runs["ruff"].startswith("ruff check") and runs["ruff"].rstrip().endswith(" .")
    assert "ruff check ." in _section("lint")
    assert runs["vulture"].strip() == "vulture" and "vulture" in _section("lint")
    threshold = r"--fail-under=(\d+)"
    ci = runs["Coverage of the lines this pull request changed"]
    assert re.findall(threshold, ci) == re.findall(threshold, _section("coverage")) == ["80"]


def test_the_python_versions_of_a_pull_request_are_in_the_sandbox():
    matrix = _load("checks.yml")["jobs"]["selfchecks"]["strategy"]["matrix"]["python"]
    on_a_pull_request = re.search(r"'(\[[^']*\])' \|\|", matrix).group(1)
    wanted = yaml.safe_load(on_a_pull_request)
    python = next(step for step in _setup() if "setup-python" in step.get("uses", ""))
    assert python["with"]["python-version"].split() == wanted
    oldest = min(wanted, key=lambda v: tuple(map(int, v.split("."))))
    venv = f".venv-{oldest}/bin/python"
    assert venv in _script()
    install = next(step["run"] for step in _setup() if step.get("name") == "Install")
    assert f"python{oldest} -m venv .venv-{oldest}" in install


def test_the_package_job_and_the_package_section_run_one_script():
    runs = [step["run"] for step in _steps("checks.yml", "package") if "run" in step]
    assert runs == ["bash scripts/check_package.sh"]
    assert "bash scripts/check_package.sh" in _section("package")


def test_zizmor_is_the_newest_and_reads_the_config_workflowlint_gives_it():
    zizmor = next(step for step in _steps("workflowlint.yml", "workflowlint")
                  if "zizmor-action" in step.get("uses", ""))
    # workflowlint takes the newest zizmor on purpose (test_workflows.py), so
    # its new audits reach CI the day they ship; the sandbox takes it too.
    assert "version" not in zizmor["with"] and "zizmor" in _pins()
    assert _pins()["zizmor"] is None
    section = _section("workflows")
    assert f"--config {zizmor['with']['config']}" in section
    assert zizmor["with"]["inputs"] in section
    assert "actionlint" in section and "actionlint-py" in _pins()


def test_the_docs_are_built_the_way_docs_yml_builds_them():
    build = next(step["run"] for step in _steps("docs.yml", "build") if step.get("name") == "Build")
    section = _section("docs")
    for command in ("python docs/site.py", "zensical build --strict",
                    'zensical build --config-file "$cfg" --strict'):
        assert command in build and command in section, command


def test_links_reads_the_files_linkcheck_reads_with_the_lychee_it_runs():
    lychee = next(step for step in _steps("linkcheck.yml", "linkcheck")
                  if "lychee-action" in step.get("uses", ""))
    ci_args = lychee["with"]["args"].replace('"', "").split()
    section = _section("links").replace("\\\n", " ").replace("'", "")
    files = [arg for arg in ci_args if not arg.startswith("--") and arg != "lychee.toml"]
    for arg in ("--config", "lychee.toml", *files):
        assert arg in section.split(), arg
    install = next(step for step in _setup() if step.get("name") == "Install lychee")
    assert install["env"]["LYCHEE"] == lychee["with"]["lycheeVersion"]


def test_the_sandbox_has_the_history_and_the_extras_the_script_reads():
    checkout = next(step for step in _setup() if "checkout" in step.get("uses", ""))
    assert checkout["with"]["fetch-depth"] == 0
    install = next(step["run"] for step in _setup() if step.get("name") == "Install")
    assert "'.[dev,docs]'" in install and "-r scripts/check-tools.txt" in install
    assert _setup()[-1]["run"] == "bash scripts/check.sh --list"
