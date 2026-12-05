#!/usr/bin/env python3
"""Git in a test reads no config of the machine running it (#1114).

`git_as_a_fresh_machine_has_it` in tests/conftest.py gives every test git as
a fresh machine has it. Before it, a test that committed in a temporary
repository passed its own name and address and took everything else from the
machine's global config; on a machine that signs every commit, the commit
waited on GPG for a passphrase and the suite hung there. The claim is checked
where it failed: a repository made here, and a plain `git commit` in it with
no `-c` of its own.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tests.support import check  # noqa: E402


def _git(where: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=where, check=True, capture_output=True,
                          text=True).stdout


def test_git_reads_the_repository_config_and_nothing_else(tmp_path):
    _git(tmp_path, "init", "-q")
    said = _git(tmp_path, "config", "--list", "--show-scope")
    scopes = {line.split("\t")[0] for line in said.splitlines()}
    check("no global or system config reaches the repository", scopes == {"local"}, said)


def test_a_plain_commit_is_made_as_the_test_and_unsigned(tmp_path):
    _git(tmp_path, "init", "-q")
    (tmp_path / "f").write_text("x\n", encoding="utf-8")
    _git(tmp_path, "add", "f")
    _git(tmp_path, "commit", "-q", "-m", "x")
    said = _git(tmp_path, "log", "-1", "--format=%an <%ae>|%cn <%ce>|%G?").strip()
    check("authored and committed as the test, with no signature",
          said == "t <t@example.com>|t <t@example.com>|N", said)


def test_config_the_environment_carries_does_not_reach_it_either():
    """`command` scope: what an agent's sandbox sets for every command in it.

    The fixture runs before any test, so the variables are set on a pytest of
    its own, which runs the scope check above under them.
    """
    root = Path(__file__).resolve().parent.parent
    env = {**os.environ,
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory",
           "GIT_CONFIG_VALUE_0": "*",
           "GIT_CONFIG_PARAMETERS": "'core.autocrlf'='input'"}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:xdist",
         f"{Path(__file__).name}::test_git_reads_the_repository_config_and_nothing_else"],
        cwd=root / "tests", env=env, capture_output=True, text=True)
    check("git -c and GIT_CONFIG_COUNT in the environment reach no test",
          done.returncode == 0, done.stdout[-2000:] + done.stderr[-2000:])
