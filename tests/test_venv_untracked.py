"""A virtual environment is never tracked, as a folder or as a link (#1800).

A `.venv` is one machine's: its interpreter and the paths it was made at. A
link named `.venv` that leads to one elsewhere is the same, and points at a
path that exists only there. `.gitignore`'s `.venv/` matches a folder only,
so `git add .` took such a link; `.venv` matches both.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(),
                                reason="not a git checkout")


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=False)


def test_no_tracked_path_is_named_venv():
    listed = _git(ROOT, "ls-files", "--", ".venv")
    assert listed.returncode == 0, listed.stderr
    assert listed.stdout == "", "a .venv is tracked: `git rm --cached .venv`"


def test_gitignore_keeps_out_a_venv_that_is_a_link(tmp_path):
    """The repository's own `.gitignore`, in a repository of its own, with
    `.venv` a link to a folder outside it: `git check-ignore` matches it."""
    repo, env = tmp_path / "repo", tmp_path / "env"
    repo.mkdir()
    env.mkdir()
    assert _git(repo, "init", "-q").returncode == 0
    shutil.copyfile(ROOT / ".gitignore", repo / ".gitignore")
    (repo / ".venv").symlink_to(env, target_is_directory=True)
    ignored = _git(repo, "check-ignore", "-v", ".venv")
    assert ignored.returncode == 0, "`.gitignore` does not match a .venv that is a link"
