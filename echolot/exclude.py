"""A private install: what `init --private` writes, kept out of git's sight.

`init` was built for a team that commits its layer. The other common case is
a person trying echolot on a repository the team shares, or one a client
owns, before anyone has agreed to add a tool to it — and `init` left that
person a diff: the layer's files, a pointer for every other agent, two lines
in `.gitignore`, a permission in `.claude/settings.json`. All of it one
`git add -A` away from a commit, the hazard `ignore.py` closed for the traces.

A private install writes the same files and adds every path it wrote to the
clone's own ignore file, `info/exclude`, which git reads like a `.gitignore`
and never commits. It writes nothing to a file git tracks: an exclude file
hides untracked files only, and a change to a tracked one shows regardless.

The paths sit in one block between two marker lines, written from the top of
the repository, since the project may live in a subdirectory of it. Every
private `init` writes the block anew, so a file a later release stops
installing drops out of it; everything outside the markers is the person's
own and is never touched. Where the file is, git says: in a worktree `.git`
is a file, and the exclude file lives in the repository it points to. That
one file is read in every checkout of the repository, so a private install
in one checkout and `init` in another share the block: `--shared` leaves it
while another checkout's private install needs it, and a private `init`
keeps the other installs' paths in it (#608).
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

BEGIN = "# >>> echolot: a private install — `echolot init --shared` takes this block out"
END = "# <<< echolot"
# A block is found by the start of its first line, so a later release can
# word the line differently and still find the blocks earlier ones wrote.
_OPENS = "# >>> echolot"


class BrokenBlock(Exception):
    """A block whose end marker is gone: where echolot's lines stop is unknown."""


_SPECIAL = re.compile(r"([\\\[\]*?])")


def escaped(rel: str) -> str:
    """A path as an ignore line names it, character for character.

    In an ignore file `[v2]` is a class matching `v` or `2`, `*` and `?` are
    wildcards, and trailing spaces are dropped. A project in `android [v2]`
    had its whole private install in plain sight of git while `init` said it
    was hidden (#738). A backslash makes each of them literal. The line
    starts with `/`, so a leading `#` or `!` never reaches the start of it.
    """
    rel = _SPECIAL.sub(r"\\\1", rel)
    stripped = rel.rstrip(" ")
    return stripped + "\\ " * (len(rel) - len(stripped))


@dataclass(frozen=True)
class Repo:
    """The repository a project sits in, as far as a private install needs it."""

    top: Path        # the working tree's top, where the patterns are anchored
    exclude: Path    # its info/exclude, wherever git keeps it
    project: Path    # the project, at the top or under it

    def pattern(self, path: Path, directory: bool = False) -> str:
        """`path` as a line of the exclude file: anchored, so it names this file and no other."""
        rel = escaped(path.resolve().relative_to(self.top).as_posix())
        return f"/{rel}/" if directory else f"/{rel}"

    def show(self) -> str:
        """The exclude file as `init` names it: from the project when it is near."""
        try:
            return self.exclude.relative_to(self.project).as_posix()
        except ValueError:
            return str(self.exclude)


def _git(cwd: Path, *args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                              timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def find(project: Path) -> Repo | None:
    """The repository `project` is in; None outside one, or with no git to ask."""
    out = _git(project, "rev-parse", "--show-toplevel", "--git-path", "info/exclude")
    lines = (out or "").splitlines()
    if len(lines) < 2:
        return None
    exclude = Path(lines[1])
    if not exclude.is_absolute():
        exclude = project / exclude
    return Repo(top=Path(lines[0]).resolve(), exclude=exclude.resolve(),
                project=project.resolve())


def checkouts(repo: Repo) -> list[Path]:
    """The other checkouts of this repository: the main one and every linked
    worktree but this one.

    Git keeps one `info/exclude` for all of them, in the common git
    directory, and has no exclude file of a worktree's own. The patterns are
    anchored at each checkout's top, so echolot's block hides the same paths
    in every checkout at once (#608).
    """
    out = _git(repo.project, "worktree", "list", "--porcelain")
    found = []
    # One block of lines per worktree, a blank line between them; a bare
    # repository's has no checkout to hide anything in.
    for block in (out or "").split("\n\n"):
        lines = block.splitlines()
        if not lines or not lines[0].startswith("worktree ") or "bare" in lines:
            continue
        path = Path(lines[0][len("worktree "):])
        try:
            if path.resolve() != repo.top and path.is_dir():
                found.append(path.resolve())
        except OSError:
            continue
    return found


def private_elsewhere(repo: Repo) -> list[Path]:
    """The project as it sits in each other checkout, where `init --private` installed.

    The block in the shared exclude file is what keeps those installs from
    git, so taking it out or writing it anew from here changes them too.
    """
    from . import hosts  # late: the choice each checkout saved
    rel = repo.project.relative_to(repo.top)
    return [top / rel for top in checkouts(repo) if hosts.load_private(top / rel)]


def unseen(repo: Repo, paths: list[Path]) -> list[Path] | None:
    """Which of `paths` git does not ignore, as it reads the ignore files now.

    Asked of git, not of the block: a line written is not a line that
    matches, and `init` and `echolot` said git ignored a private install
    that it saw whole (#738). None when git could not be asked.
    """
    if not paths:
        return []
    try:
        done = subprocess.run(
            ["git", "check-ignore", "--no-index", "-z", "--stdin"], cwd=repo.project,
            input="\0".join(str(p) for p in paths) + "\0", capture_output=True,
            text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    # 0: some are ignored, 1: none is; anything else is git failing.
    if done.returncode not in (0, 1):
        return None
    ignored = {Path(p).resolve() for p in done.stdout.split("\0") if p}
    ignored |= {(repo.project / p).resolve() for p in done.stdout.split("\0") if p}
    return [p for p in paths if p.resolve() not in ignored]


@dataclass(frozen=True)
class Rule:
    """The ignore line that decides a path, as `git check-ignore -v` names it."""

    source: Path     # the ignore file, absolute
    line: int
    pattern: str


def ignored_by(repo: Repo, paths: list[Path]) -> dict[Path, Rule] | None:
    """Which of `paths` git ignores, each with the line that does it.

    The other side of `unseen`, for a shared install: there git ignoring the
    layer is the fault, since the team gets only what git sees, and a
    `.gitignore` with `.claude` in it took every file `init` wrote while it
    said the layer was installed (#1110). A file git tracks is not ignored,
    whatever matches it: its changes show, so it is asked without
    `--no-index`. A line that starts with `!` decides that a path is not
    ignored and is left out. None when git could not be asked.
    """
    if not paths:
        return {}
    named = {p.resolve().relative_to(repo.project).as_posix(): p for p in paths}
    try:
        done = subprocess.run(
            ["git", "check-ignore", "-v", "-z", "--stdin"], cwd=repo.project,
            input="\0".join(named) + "\0", capture_output=True, text=True,
            timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode not in (0, 1):
        return None
    # Four fields a path: the ignore file (from the top of the working tree,
    # or as configured for a global one), its line, the pattern, the path.
    fields = done.stdout.split("\0")
    found: dict[Path, Rule] = {}
    for at in range(0, len(fields) - 3, 4):
        source, line, pattern, path = fields[at:at + 4]
        if not source or pattern.startswith("!") or path not in named:
            continue
        try:
            number = int(line)
        except ValueError:
            continue
        found[named[path]] = Rule((repo.top / Path(source).expanduser()).resolve(),
                                  number, pattern)
    return found


def tracked(repo: Repo, paths: list[Path]) -> set[Path]:
    """Which of `paths` git tracks: the files a private install may not write."""
    if not paths:
        return set()
    out = _git(repo.project, "ls-files", "-z", "--full-name", "--",
               *(str(p) for p in paths))
    named = {repo.top / name for name in (out or "").split("\0") if name}
    return {p for p in paths if p.resolve() in named}


def _span(text: str) -> tuple[int, int] | None:
    """Where echolot's block is in the file: from its first line to past its last.

    None when there is none. A block that opens and never closes raises
    BrokenBlock: the lines after its opening may be the person's own, and
    writing a new block there would put an end marker under them, so the
    next rewrite would take them away with echolot's.
    """
    start = 0 if text.startswith(_OPENS) else text.find("\n" + _OPENS) + 1
    if start == 0 and not text.startswith(_OPENS):
        return None
    end = text.find("\n" + END, start)
    if end < 0:
        raise BrokenBlock
    end += len(END) + 1
    if text[end:end + 1] == "\n":
        end += 1
    return start, end


def _broken(repo: Repo) -> str:
    return (f"! {repo.show()} has echolot's block without its end line — left "
            f"alone, and nothing was kept from git. Put `{END}` on its own line "
            f"where the block ends, or delete the block, then run `echolot init` "
            f"again.")


def _load(path: Path) -> str:
    """The exclude file's text, byte for byte.

    Git reads it as bytes, and a person's comment may be in any encoding:
    one Latin-1 `é` stopped `init --private` halfway with a codec error
    that named no file, the layer written and nothing kept from git, and
    `init --shared` stopped the same way (#739). Bytes that are not UTF-8
    are carried through as they are, and so are the file's line endings.
    """
    with path.open(encoding="utf-8", errors="surrogateescape", newline="") as f:
        return f.read()


def _save(path: Path, text: str) -> None:
    """Write what `_load` read, with the same bytes outside echolot's block."""
    with path.open("w", encoding="utf-8", errors="surrogateescape", newline="") as f:
        f.write(text)


def read(repo: Repo) -> list[str] | None:
    """The block's lines, or None when there is no block."""
    try:
        text = _load(repo.exclude)
        span = _span(text)
    except (OSError, BrokenBlock):
        return None
    if span is None:
        return None
    return text[span[0]:span[1]].splitlines()[1:-1]


def write(repo: Repo, patterns: list[str]) -> str:
    """Put the block in place, every pattern once; returns what `init` prints."""
    try:
        text = _load(repo.exclude) if repo.exclude.exists() else ""
    except OSError as e:
        return f"! {repo.show()} could not be read ({e.strerror}) — nothing was kept from git"
    kept = list(dict.fromkeys(patterns))
    block = "\n".join([BEGIN, *kept, END]) + "\n"
    try:
        span = _span(text)
    except BrokenBlock:
        return _broken(repo)
    if span is not None:
        new = text[:span[0]] + block + text[span[1]:]
    else:
        new = text + ("\n" if text and not text.endswith("\n") else "") + block
    if new == text:
        return f"= {repo.show()} ({len(kept)} paths kept from git, current)"
    try:
        repo.exclude.parent.mkdir(parents=True, exist_ok=True)
        _save(repo.exclude, new)
    except OSError as e:
        return f"! {repo.show()} could not be written ({e.strerror}) — nothing was kept from git"
    return f"{'↑' if span else '+'} {repo.show()} ({len(kept)} paths kept from git)"


def remove(repo: Repo) -> bool:
    """Take echolot's block out of the exclude file. True when there was one;
    a block without its end line is left for a person, as `write` leaves it."""
    try:
        text = _load(repo.exclude)
        span = _span(text)
    except (OSError, BrokenBlock):
        return False
    if span is None:
        return False
    _save(repo.exclude, text[:span[0]] + text[span[1]:])
    return True


def changed(repo: Repo, paths: list[Path]) -> set[Path]:
    """Which of `paths` git tracks and has otherwise than its last commit.

    Empty where git cannot be asked, or the repository has no commit yet.
    """
    if not paths:
        return set()
    out = _git(repo.top, "diff", "--name-only", "-z", "HEAD", "--",
               *(str(p) for p in paths))
    named = {(repo.top / name).resolve() for name in (out or "").split("\0") if name}
    return {p for p in paths if p.resolve() in named}


def at_head(repo: Repo, path: Path) -> bytes | None:
    """The file as the last commit has it; None where git cannot say."""
    rel = path.resolve().relative_to(repo.top).as_posix()
    try:
        done = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=repo.top,
                              capture_output=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def _settings_edit(now: bytes, head: bytes | None) -> tuple[bool, bool]:
    """(echolot's permission is in `now` and not in `head`, it is all that differs)."""
    import json

    from . import layer  # late: layer imports this module's callers
    try:
        template = json.loads((layer.CLAUDE_DIR / "settings.json").read_text(encoding="utf-8"))
        mine = json.loads(now)
        theirs = json.loads(head) if head is not None else None
    except (OSError, ValueError):
        return False, False
    if not isinstance(mine, dict) or layer._fold(template, mine) != mine:
        return False, False
    if theirs is None:
        return True, mine == template
    if not isinstance(theirs, dict) or layer._fold(template, theirs) == theirs:
        return False, False
    return True, mine == layer._fold(template, theirs)


def _ignore_edit(now: bytes, head: bytes | None) -> tuple[bool, bool]:
    """(echolot's lines are in `now` and not in `head`, they are all that differs)."""
    from . import ignore
    try:
        text, before = now.decode("utf-8"), (head or b"").decode("utf-8")
    except UnicodeDecodeError:
        return False, False
    if not set(ignore.missing(before)) - set(ignore.missing(text)):
        return False, False
    ours = {"", ignore.HEADER, *ignore.PATTERNS}
    return True, (text.startswith(before)
                  and all(line.strip() in ours for line in text[len(before):].splitlines()))


def shared_edits(repo: Repo) -> tuple[list[str], list[str], list[Path]]:
    """What a shared `init` changed here that a private one would not have:
    (taken out, left in, to keep from git).

    A shared install adds echolot's permission to `.claude/settings.json`
    and its lines to `.gitignore`. A private one writes neither, and an
    exclude file hides untracked files only: after a shared install the two
    stayed modified in `git status`, while `init --private` said git saw
    none of it (#929). Where echolot's edit is all that differs from the
    last commit, the file is put back as committed. Where the file carries
    other changes too, it is left as it is and named. A file the shared
    install created, holding nothing but echolot's, is kept from git with the
    rest of the private install.
    """
    project = repo.project
    files = [p for p in (project / ".claude" / "settings.json", project / ".gitignore")
             if p.is_file() and not p.is_symlink()]
    known = tracked(repo, files)
    differ = changed(repo, sorted(known))
    taken, left, hide = [], [], []
    for path in files:
        if path in known and path not in differ:
            continue
        head = at_head(repo, path) if path in known else None
        if path in known and head is None:
            continue
        try:
            now = path.read_bytes()
        except OSError:
            continue
        edit = _settings_edit if path.name == "settings.json" else _ignore_edit
        ours, alone = edit(now, head)
        if not ours:
            continue
        name = path.relative_to(project).as_posix()
        if path not in known:
            if alone:
                hide.append(path)
            continue
        if not alone:
            left.append(name)
            continue
        try:
            path.write_bytes(head)
        except OSError:
            left.append(name)
            continue
        taken.append(name)
    return taken, left, hide
