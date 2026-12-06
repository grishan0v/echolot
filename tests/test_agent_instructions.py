"""The rules an agent gets for one part of the tree, held to the tree.

`.github/instructions/*.instructions.md` are the path-specific instructions
of GitHub's Copilot coding agent and code review: each one applies to the
files its `applyTo` globs match. Claude Code reads the same files through
`.claude/rules/<name>.md`, a link to each, and loads one when it opens a
file its `paths` globs match. The two lists are one rule written twice, so
they must not drift apart, and a link must not point at nothing.

A glob that matches nothing applies to nothing, and nothing says so; a path
or a heading a rule names can be renamed under it. Both are read out of the
files here.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tests.test_docs import _anchors, _unfenced

ROOT = Path(__file__).resolve().parent.parent
FOLDER = ROOT / ".github" / "instructions"
RULES = ROOT / ".claude" / "rules"
FILES = sorted(FOLDER.glob("*.md"))
FRONT = re.compile(r'\A---\napplyTo: "([^"\n]+)"\npaths:\n((?:  - "[^"\n]+"\n)+)---\n')
NAMED = re.compile(r"`((?:echolot|tests|docs|\.github)/[A-Za-z0-9_./-]+\.[a-z]+)`")


def test_there_are_instructions_and_each_is_named_for_copilot():
    assert FILES, "no file in .github/instructions"
    assert all(path.name.endswith(".instructions.md") for path in FILES), (
        "Copilot reads only files named <name>.instructions.md")


def _globs(path: Path) -> tuple[list[str], list[str]]:
    """The globs of `applyTo` and of `paths`, in their order."""
    found = FRONT.match(path.read_text(encoding="utf-8"))
    assert found, (f"{path.name} does not open with a front matter of `applyTo` and "
                   "then `paths`, a list of quoted globs, and nothing else")
    apply_to = [glob.strip() for glob in found.group(1).split(",")]
    return apply_to, re.findall(r'  - "([^"\n]+)"\n', found.group(2))


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_every_glob_of_apply_to_matches_a_file(path):
    globs, _ = _globs(path)
    empty = [glob for glob in globs if not any(p.is_file() for p in ROOT.glob(glob))]
    assert not empty, f"{path.name}: applyTo matches no file for {', '.join(empty)}"


@pytest.mark.parametrize("path", FILES, ids=lambda path: path.name)
def test_paths_lists_the_globs_of_apply_to(path):
    apply_to, paths = _globs(path)
    assert paths == apply_to, (
        f"{path.name}: Claude Code's `paths` {paths} is not Copilot's `applyTo` {apply_to}")


def test_every_rule_of_claude_code_is_a_link_to_one_instructions_file():
    rules = sorted(RULES.iterdir()) if RULES.is_dir() else []
    wrong = [rule.name for rule in rules
             if not rule.is_symlink() or rule.resolve().parent != FOLDER
             or rule.resolve().name != rule.name.removesuffix(".md") + ".instructions.md"]
    assert not wrong, (f"in .claude/rules, not a link to .github/instructions/"
                       f"<name>.instructions.md: {', '.join(wrong)}")
    linked = {rule.resolve() for rule in rules}
    missing = [path.name for path in FILES if path not in linked]
    assert not missing, f"no link in .claude/rules for {', '.join(missing)}"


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
