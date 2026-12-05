"""Which project a run works on: decided once, before the command starts.

`resolve` answers it once, in `main()`, and every command and the run log
read the answer, so a command run from `app/` and its run log agree on the
project:

1. the config `-c` names, if it names one: the project is the nearest
   folder from the config's upwards that holds an `echolot.yml`, within the
   checkout, else the config's own folder (`owner`);
2. else the nearest `echolot.yml` from here upwards, stopping at the top of
   the git checkout, the way git finds `.git`;
3. else, in a linked worktree, the main checkout's `echolot.yml`, with the
   worktree as the project and the checkout (`lent`);
4. else here, as a project not set up yet.

`reflect --project` and `init --into` name the project folder itself, and its
`echolot.yml` is the config.

The checkout the sources are read from is one more answer: `--root`, else
`project.root`, else the config's folder; the worktree, for a config of the
main checkout's.
"""

from __future__ import annotations

import argparse
import contextlib
import os
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path, PurePath

CONFIG = "echolot.yml"


@dataclass(frozen=True)
class Project:
    """The project a run works on, and how it was found.

    `found` is how: `named` (-c), `folder` (`--project` / `--into`), `here`
    (`echolot.yml` in the working directory), `above` (in a folder above it),
    `main` (none up to the top of a linked worktree, and the main checkout's
    read in its place: the worktree is the project) or `none` (nowhere: the
    working directory, not set up yet). `main_checkout` is the main checkout
    whenever the walk ended at the top of a linked worktree, with or without
    a config there.
    """

    folder: Path            # the project: where `.echolot/` and the run log live
    config: Path            # its config; not there before setup, or when -c names a typo
    found: str
    here: Path              # where the command was run from
    root_flag: Path | None = None   # `--root`, as given
    local: Path | None = None       # `--local`, as given
    main_checkout: Path | None = None   # of the linked worktree the walk ended in

    @property
    def echolot(self) -> Path:
        """`.echolot/`: the investigation, the reports, the run log."""
        return self.folder / ".echolot"

    @property
    def set_up(self) -> bool:
        """A config is there to read."""
        return self.config.is_file()

    @property
    def named(self) -> bool:
        """`-c` named the config."""
        return self.found == "named"

    @property
    def lent(self) -> bool:
        """The config is the main checkout's, read in a linked worktree."""
        return self.found == "main"

    @cached_property
    def root(self) -> Path:
        """The checkout the sources are read from: `--root`, else the
        worktree for a config lent by the main checkout, else `project.root`
        from the config's folder, else the config's folder.

        A config that does not load names no `project.root`: the command that
        reads it says why, and this is the config's folder meanwhile.
        """
        if self.root_flag is not None:
            return self.root_flag.resolve()
        if self.lent:
            return self.folder
        home = self.config.parent if self.set_up else self.folder
        if not self.set_up:
            return home
        from .config import Config
        with contextlib.suppress(Exception):
            return Config.load(self.config, self.local).sources
        return home

    def shown(self, path: Path | None = None) -> str:
        """`path` (the config by default) as a person types it from here:
        `echolot.yml`, `../echolot.yml`; absolute on another drive."""
        path = self.config if path is None else path
        try:
            return PurePath(os.path.relpath(path, self.here)).as_posix()
        except (OSError, ValueError):
            return path.as_posix()


def _given(value, here: Path) -> Path | None:
    """A path flag as given, from `here`."""
    return here / Path(value).expanduser() if value not in (None, "") else None


def nearest(here: Path) -> Path | None:
    """The `echolot.yml` of `here` or the nearest folder above it that holds
    one, up to the top of the git checkout `here` is in."""
    for folder in (here, *here.parents):
        found = folder / CONFIG
        with contextlib.suppress(OSError):
            if found.is_file():
                return found
        with contextlib.suppress(OSError):
            if (folder / ".git").exists():
                return None
    return None


def linked(here: Path) -> tuple[Path, Path] | None:
    """The top of the linked worktree `here` is in and its main checkout;
    None in a main checkout, outside git, or in a worktree of a repository
    whose git directory is not the main checkout's `.git`.

    A linked worktree's `.git` is a file naming its git directory,
    `<main>/.git/worktrees/<name>`, and the main checkout is the folder of
    the common directory, what `git rev-parse --git-common-dir` names: read
    from the file, as Codex's trust does, so no git runs to ask.
    """
    from .codex import _main_root  # late: the one reading of a worktree's `.git`
    for folder in (here, *here.parents):
        with contextlib.suppress(OSError):
            if (folder / ".git").exists():
                main = _main_root(folder)
                return (folder, main.resolve()) if main is not None else None
    return None


# The config `resolve` last read from a main checkout, and the worktree it
# was read for: that run's project, which `owner` answers for the config.
_lent: tuple[Path, Path] | None = None


def owner(config: Path) -> Path:
    """The project a named config belongs to: the folder of the nearest
    `echolot.yml` from the config's folder upwards, within its checkout, and
    the config's own folder when there is none; and the worktree, for the
    main checkout's config the last `resolve` lent to a linked worktree.

    A second config kept beside the first, or under `.echolot/` to try
    another window, is one more way to run the same project: which config is
    read does not change, only whose run it is, and its run log, reports and
    kept readings are the project's. A lent config writes the worktree's
    `.echolot/`, so two worktrees do not write into one folder.
    """
    if _lent is not None and config.resolve() == _lent[0]:
        return _lent[1]
    found = nearest(config.parent)
    return found.parent if found is not None else config.parent


def resolve(args: argparse.Namespace | None = None, here: Path | None = None) -> Project:
    """The project `args` work on, from `here` (the working directory).

    A config lent by the main checkout is recorded for `owner`, and any
    earlier one forgotten: the run reads one answer.
    """
    global _lent
    _lent = None
    args = args if args is not None else argparse.Namespace()
    here = (here or Path.cwd()).resolve()
    root_flag = _given(getattr(args, "root", None), here)
    local = _given(getattr(args, "local", None), here)
    config = getattr(args, "config", None)
    named = config not in (None, "", CONFIG)

    folder = None
    for flag in ("project", "into"):        # reflect --project, init --into
        value = getattr(args, flag, None)
        if isinstance(value, str) and value:
            folder = (here / Path(value).expanduser()).resolve()
    if named:
        path = (here / Path(config).expanduser()).resolve()
        if folder is None:
            folder = owner(path) if path.is_file() else here
        return Project(folder, path, "named", here, root_flag, local)
    if folder is not None:
        return Project(folder, folder / CONFIG, "folder", here, root_flag, local)
    found = nearest(here)
    if found is None:
        worktree = linked(here)
        if worktree is None:
            return Project(here, here / CONFIG, "none", here, root_flag, local)
        top, main = worktree
        if not (main / CONFIG).is_file():
            return Project(here, here / CONFIG, "none", here, root_flag, local, main)
        _lent = (main / CONFIG, top)
        return Project(top, main / CONFIG, "main", here, root_flag, local, main)
    return Project(found.parent, found, "here" if found.parent == here else "above",
                   here, root_flag, local)
