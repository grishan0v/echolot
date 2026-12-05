"""The custom agents Copilot offers on this repository, held to what it reads.

A file in `.github/agents/` named `<name>.agent.md` is a custom agent of the
Copilot coding agent: whoever assigns an issue to Copilot picks it from a
list. GitHub skips a profile it cannot read, such as one with no
`description`, and nothing reports it. The profile also names paths and
links into the tree, which can be renamed under it. Both are read out of
the files here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from tests.test_docs import _anchors, _unfenced

ROOT = Path(__file__).resolve().parent.parent
FILES = sorted((ROOT / ".github" / "agents").glob("*.md"))
FRONT = re.compile(r"\A---\n(.*?)\n---\n(.*)\Z", re.S)
NAMED = re.compile(r"`((?:echolot|tests|docs|\.github)/[A-Za-z0-9_./-]+\.[a-z]+)`")
# What GitHub reads in a profile, and the tool aliases it knows.
KEYS = {"name", "description", "target", "tools", "model", "mcp-servers", "metadata",
        "disable-model-invocation", "user-invocable"}
TOOLS = {"execute", "read", "edit", "search", "agent", "web", "todo"}
BODY_LIMIT = 30_000


def _profile(path: Path) -> tuple[dict, str]:
    found = FRONT.match(path.read_text(encoding="utf-8"))
    assert found, f"{path.name} does not open with a front matter"
    return yaml.safe_load(found.group(1)), found.group(2)


def test_there_is_an_agent_and_each_is_named_as_github_reads_it():
    assert FILES, "no profile in .github/agents"
    for path in FILES:
        assert re.fullmatch(r"[A-Za-z0-9._-]+\.agent\.md", path.name), path.name


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_a_profile_has_what_github_needs_and_nothing_it_ignores(path):
    front, body = _profile(path)
    assert isinstance(front.get("description"), str) and front["description"].strip()
    assert set(front) <= KEYS, f"{path.name}: keys GitHub does not read: {set(front) - KEYS}"
    assert front.get("name", path.name[:-len(".agent.md")]) == path.name[:-len(".agent.md")]
    assert front.get("target", "github-copilot") in ("github-copilot", "vscode")
    tools = front.get("tools", [])
    tools = tools.split(",") if isinstance(tools, str) else tools
    unknown = [t for t in map(str.strip, tools) if t != "*" and "/" not in t and t not in TOOLS]
    assert not unknown, f"{path.name}: tools GitHub would drop: {unknown}"
    assert len(body) <= BODY_LIMIT, f"{path.name}: {len(body)} characters past {BODY_LIMIT}"


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_path_and_heading_a_profile_names_is_there(path):
    text = _unfenced(path)
    missing = [rel for rel in NAMED.findall(text) if not (ROOT / rel).exists()]
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        name, _, fragment = target.partition("#")
        page = (path.parent / name).resolve()
        if not page.exists():
            missing.append(target)
        elif fragment and page.suffix == ".md" and fragment not in _anchors(page):
            missing.append(target)
    assert not missing, f"{path.name} names what the tree does not have: {', '.join(missing)}"


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_a_profile_runs_the_checks_through_the_script(path):
    """scripts/check.sh is the one list of what a pull request runs, and
    tests/test_check_script.py holds it to the workflows. A profile that
    lists the commands itself goes stale the day one of them changes."""
    _, body = _profile(path)
    commands = "\n".join(re.findall(r"```(?:bash|sh)\n(.*?)```", body, re.S))
    assert not re.search(r"^\s*(pytest|ruff|vulture|diff-cover)\b", commands, re.M), (
        f"{path.name} lists check commands; run scripts/check.sh instead")
    assert "scripts/check.sh" in body
