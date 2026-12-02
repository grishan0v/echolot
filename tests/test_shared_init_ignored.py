#!/usr/bin/env python3
"""A shared `init` into a repository whose ignore files take the layer (#1110).

A shared layer reaches the team through git and nothing else. A `.gitignore`
with `.claude` in it took every file `init` wrote, while `init` listed each
one and said "Layer installed.". Now it asks git, and where git ignores any
of the layer it names the files and the line that does it, and still exits 0:
the layer is installed in this checkout, which is what the person may want.

Each test gets git as a fresh machine has it (tests/conftest.py), so a global
ignore file on the machine running the suite decides nothing here.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import exclude, layer  # noqa: E402
from tests.support import check  # noqa: E402
from tests.test_private_init import (  # noqa: E402
    _git, _init, _main_and_worktree, _repo, _status)

SENTENCE = "The layer is installed in this checkout, but the team gets"


def _said(out: str) -> str:
    """The warning as one line, however it was wrapped."""
    return " ".join(out.split())


def test_a_gitignore_that_ignores_the_layer_is_named_with_its_line(
        tmp_path: Path, capsys) -> None:
    project = _repo(tmp_path / "app", {".gitignore": "build/\n# tools\n.claude\n"})
    out = _said(_init(project, capsys, "--for", "claude"))

    check("git sees no file of the layer",
          not any(".claude/" in line for line in _status(project)), _status(project))
    check("init names .claude/, the file and the line that ignores it",
          ".claude/ is ignored by `.gitignore` (line 3: `.claude`)." in out, out)
    check("and says what the team gets, and the two ways on",
          f"{SENTENCE} it only if the files are added with `git add -f`, or that "
          f"line is narrowed. `init --private` keeps it out of git on purpose." in out, out)

    again = _said(_init(project, capsys))
    check("a later init says it again, the layer being current",
          "Layer is current." in again and "line 3: `.claude`" in again, again)


def test_a_rule_that_ignores_some_files_names_those(tmp_path: Path, capsys) -> None:
    project = _repo(tmp_path / "app", {".gitignore": ".claude/settings.json\n"})
    out = _said(_init(project, capsys, "--for", "claude"))

    check("only that file is named, with its line",
          "git ignores part of .claude/: .claude/settings.json by `.gitignore` "
          "(line 1: `.claude/settings.json`)." in out, out)
    check("and the sentence speaks of that file",
          f"{SENTENCE} that file only if it is added with `git add -f`" in out, out)


def test_a_rule_in_the_projects_own_folder_is_named_from_the_project(
        tmp_path: Path, capsys) -> None:
    top = _repo(tmp_path / "repo", {"android/.gitignore": "/.claude/skills/\n"})
    project = top / "android"
    out = _said(_init(project, capsys, "--for", "claude"))
    skills = [src for src in layer.template_files()
              if src.relative_to(layer.CLAUDE_DIR).parts[0] == "skills"]

    folder = os.path.commonpath([f".claude/{src.relative_to(layer.CLAUDE_DIR).as_posix()}"
                                 for src in skills])
    check("the skills are named as one folder, by the project's .gitignore",
          f"git ignores part of .claude/: the {len(skills)} files under {folder}/ by "
          f"`.gitignore` (line 1: `/.claude/skills/`)." in out, out)
    check("and the sentence speaks of those files",
          f"{SENTENCE} those files only if they are added with `git add -f`" in out, out)
    check("and the rest is not", "settings.json" not in out.split("git ignores")[-1]
          .split(SENTENCE)[0], out)


def test_a_file_the_team_tracks_is_not_called_ignored(tmp_path: Path, capsys) -> None:
    project = _repo(tmp_path / "app", {".gitignore": ".claude\n"})
    _init(project, capsys, "--for", "claude")
    _git(project, "add", "-f", ".claude")
    _git(project, "commit", "-q", "-m", "the layer")

    out = _said(_init(project, capsys))
    check("a layer added with `git add -f` reaches the team: nothing is said",
          SENTENCE not in out and "ignored" not in out, out)


def test_a_repository_that_ignores_nothing_of_the_layer_hears_nothing_new(
        tmp_path: Path, capsys) -> None:
    project = _repo(tmp_path / "app", {".gitignore": "build/\n"})
    out = _said(_init(project, capsys, "--for", "claude"))
    check("no word of it", SENTENCE not in out and "ignored" not in out, out)
    check("and git sees the layer",
          any(".claude/skills/echolot/SKILL.md" in line for line in _status(project)),
          _status(project))


def test_outside_git_nothing_new(tmp_path: Path, capsys) -> None:
    project = tmp_path / "loose"
    project.mkdir()
    out = _said(_init(project, capsys, "--for", "claude"))
    check("no word of it", SENTENCE not in out, out)


def test_a_private_install_is_not_warned_of_what_it_did_on_purpose(
        tmp_path: Path, capsys) -> None:
    project = _repo(tmp_path / "app")
    out = _said(_init(project, capsys, "--private", "--for", "claude"))
    check("the block keeps it from git, and nothing calls that a fault",
          exclude.read(exclude.find(project)) and SENTENCE not in out, out)


def test_echolots_own_block_left_for_another_checkout_is_said_once(
        tmp_path: Path, capsys) -> None:
    """`--shared` beside another checkout's private install already says the
    block stays and names `git add -f`; this warning does not say it again."""
    main_tree, worktree = _main_and_worktree(tmp_path)
    _init(main_tree, capsys, "--private", "--for", "claude")
    out = _said(_init(worktree, capsys, "--for", "claude", "--shared"))
    check("the block stays, said where --shared says it",
          "echolot's block stays" in out, out)
    check("and not again as a rule that ignores the layer", SENTENCE not in out, out)
