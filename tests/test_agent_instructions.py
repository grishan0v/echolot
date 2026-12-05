"""The rules an agent gets for one part of the tree, held to the tree.

`.github/instructions/*.instructions.md` are the path-specific instructions
of GitHub's Copilot coding agent and code review: each one applies to the
files its `applyTo` globs match. A glob that matches nothing applies to
nothing, and nothing says so; a path or a heading a rule names can be
renamed under it. Both are read out of the files here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.test_docs import _anchors, _unfenced

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / ".github" / "instructions"
FILES = sorted(FOLDER.glob("*.md"))
FRONT = re.compile(r'\A---\napplyTo: "([^"\n]+)"\n---\n')
NAMED = re.compile(r"`((?:echolot|tests|docs|\.github)/[A-Za-z0-9_./-]+\.[a-z]+)`")


def test_there_are_instructions_and_each_is_named_for_copilot():
    assert FILES, "no file in .github/instructions"
    assert all(path.name.endswith(".instructions.md") for path in FILES), (
        "Copilot reads only files named <name>.instructions.md")


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_glob_of_apply_to_matches_a_file(path):
    found = FRONT.match(path.read_text(encoding="utf-8"))
    assert found, f"{path.name} does not open with a front matter of `applyTo` alone"
    globs = [glob.strip() for glob in found.group(1).split(",")]
    empty = [glob for glob in globs if not any(p.is_file() for p in ROOT.glob(glob))]
    assert not empty, f"{path.name}: applyTo matches no file for {', '.join(empty)}"


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_path_and_heading_a_rule_names_is_there(path):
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


def test_agents_md_sends_an_agent_to_them():
    assert "](.github/instructions/)" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")
