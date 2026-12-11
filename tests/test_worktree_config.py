"""A linked worktree reads the main checkout's `echolot.yml` when it has none.

The setup is a common one: `echolot.yml` and `.echolot/` only in the main
checkout, hidden from git through `info/exclude`, and the work done in a
worktree `git worktree add` made. From there no config is up the tree, since
the walk stops at the worktree's top, and the one in the main checkout is
read in its place, with the worktree as the project and the checkout. Each
case here is made by git itself, not by hand-written `.git` files.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from echolot import project as project_mod  # noqa: E402
from echolot import recorder  # noqa: E402
from echolot.main import build_parser, main  # noqa: E402
from tests.support import check  # noqa: E402

CONFIG = "project:\n  package: com.example.app\n"
HINT = "in a linked worktree, name the main checkout's config with `-c <path> --root .`"
NONE = "none — no echolot.yml here or in a folder above it, up to the top of the checkout"


def _git(where: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t",
         "-c", "commit.gpgsign=false", *args],
        cwd=where, check=True, capture_output=True, text=True).stdout


def _checkouts(tmp_path: Path, *, config: bool = True) -> tuple[Path, Path]:
    """A main checkout, its config hidden through `info/exclude` when there
    is one, and a linked worktree of it with a folder in it."""
    main_tree = tmp_path / "main"
    main_tree.mkdir()
    _git(main_tree, "init", "-q")
    (main_tree / "README.md").write_text("# app\n", encoding="utf-8")
    (main_tree / "src").mkdir()
    (main_tree / "src/App.kt").write_text("class App\n", encoding="utf-8")
    _git(main_tree, "add", "-A")
    _git(main_tree, "commit", "-q", "-m", "the team's")
    if config:
        (main_tree / "echolot.yml").write_text(CONFIG, encoding="utf-8")
        with (main_tree / ".git/info/exclude").open("a", encoding="utf-8") as f:
            f.write("/echolot.yml\n/.echolot/\n")
    _git(main_tree, "worktree", "add", "-q", "--detach", str(tmp_path / "wt"))
    return main_tree.resolve(), (tmp_path / "wt").resolve()


def _status(where: Path, monkeypatch, capsys, *argv: str) -> tuple[str, str]:
    monkeypatch.chdir(where)
    with recorder.isolated():
        main(list(argv))
    out = capsys.readouterr().out
    return out.splitlines()[0], next(line for line in out.splitlines()
                                     if line.startswith("config"))


def test_a_worktree_without_a_config_reads_the_main_checkouts(tmp_path: Path) -> None:
    main_tree, wt = _checkouts(tmp_path)
    check("git leaves the config out of the worktree", not (wt / "echolot.yml").exists()
          and (wt / ".git").is_file())
    for here in (wt, wt / "src"):
        got = project_mod.resolve(None, here=here)
        check(f"from {here.relative_to(wt.parent)}: the main checkout's config",
              (got.config, got.found) == (main_tree / "echolot.yml", "main"), got)
        check("the worktree is the project and the checkout",
              (got.folder, got.root, got.echolot) == (wt, wt, wt / ".echolot"), got)
        check("and it is set up", got.set_up)


def test_status_in_the_worktree_names_the_main_checkouts_config(tmp_path: Path, monkeypatch,
                                                                 capsys) -> None:
    main_tree, wt = _checkouts(tmp_path)
    head, config = _status(wt / "src", monkeypatch, capsys)
    check("the project is the worktree", head.endswith(str(wt)), head)
    check("the config line names the main checkout's, and why",
          config.split(None, 1)[1].startswith(
              f"{main_tree / 'echolot.yml'} (the main checkout's; this is a linked worktree) · "),
          config)


def test_analyze_in_the_worktree_needs_no_c_and_writes_the_worktree_s_report(
        tmp_path: Path, monkeypatch, capsys) -> None:
    from echolot import fixture
    main_tree, wt = _checkouts(tmp_path)
    (wt / "t.perfetto-trace").write_bytes(fixture.build())
    monkeypatch.chdir(wt)
    with recorder.isolated():
        code = main(["analyze", "t.perfetto-trace"])
    err = capsys.readouterr().err
    check("analyze runs without -c or --root", code == 0, err)
    said = f"config: {main_tree / 'echolot.yml'} (the main checkout's; this is a linked worktree)"
    check("and says once whose config it read", err.count(said) == 1, err)
    check("the report is the worktree's", (wt / ".echolot/out/report.json").is_file())
    check("and nothing is written into the main checkout's .echolot/",
          not (main_tree / ".echolot").exists(),
          sorted(p.relative_to(main_tree).as_posix() for p in (main_tree / ".echolot").rglob("*")))


def test_a_worktree_with_a_config_of_its_own_reads_that_one(tmp_path: Path, monkeypatch,
                                                            capsys) -> None:
    _main, wt = _checkouts(tmp_path)
    (wt / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    got = project_mod.resolve(None, here=wt / "src")
    check("its own config, found above", (got.config, got.found, got.folder, got.root)
          == (wt / "echolot.yml", "above", wt, wt), got)
    _head, config = _status(wt, monkeypatch, capsys)
    check("and status names it as before", config.split()[1] == "echolot.yml"
          and "main checkout" not in config, config)


def test_no_config_anywhere_says_how_to_name_one(tmp_path: Path, monkeypatch, capsys) -> None:
    _main, wt = _checkouts(tmp_path, config=False)
    got = project_mod.resolve(None, here=wt / "src")
    check("no config: here, not set up", (got.folder, got.found, got.set_up)
          == (wt / "src", "none", False), got)
    _head, config = _status(wt, monkeypatch, capsys)
    check("the none line, with the -c … --root . hint", NONE in config and HINT in config, config)


def test_a_plain_clone_is_unchanged(tmp_path: Path, monkeypatch, capsys) -> None:
    main_tree, _wt = _checkouts(tmp_path, config=False)
    got = project_mod.resolve(None, here=main_tree / "src")
    check("no config: here, not set up", (got.folder, got.found) == (main_tree / "src", "none"),
          got)
    _head, config = _status(main_tree, monkeypatch, capsys)
    check("the none line, and no hint about worktrees", NONE in config and HINT not in config,
          config)
    (main_tree / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    got = project_mod.resolve(None, here=main_tree / "src")
    check("its own config", (got.config, got.found, got.folder)
          == (main_tree / "echolot.yml", "above", main_tree), got)


def test_c_and_root_win_over_the_main_checkouts_config(tmp_path: Path) -> None:
    main_tree, wt = _checkouts(tmp_path)
    parser = build_parser()
    other = tmp_path / "other"
    other.mkdir()
    got = project_mod.resolve(parser.parse_args(["analyze", "x", "--root", str(other)]), here=wt)
    check("--root names the checkout", (got.found, got.folder, got.root)
          == ("main", wt, other.resolve()), got)
    (wt / "mine.yml").write_text(CONFIG, encoding="utf-8")
    got = project_mod.resolve(parser.parse_args(["status", "-c", "mine.yml"]), here=wt)
    check("-c names the config", (got.found, got.config) == ("named", wt / "mine.yml"), got)
    got = project_mod.resolve(parser.parse_args(
        ["analyze", "x", "-c", str(main_tree / "echolot.yml"), "--root", "."]), here=wt)
    check("-c naming the main checkout's config is read as named, as before",
          (got.found, got.folder, got.root) == ("named", main_tree, wt), got)
    check("and that config is the main checkout's own again",
          project_mod.owner(main_tree / "echolot.yml") == main_tree)


def test_a_checks_steps_record_where_they_read_in_a_worktree(tmp_path: Path) -> None:
    """#1838: the page in a worktree with the main checkout's config ran
    `collect -c <main>/echolot.yml`, which named the main checkout as the
    project, so the traces went to its `.echolot/` while `analyze` read the
    worktree's. The steps run in the project's folder and find the lent
    config there by themselves: each one's project is the worktree."""
    from echolot import check as check_mod
    main_tree, wt = _checkouts(tmp_path)
    found = project_mod.resolve(None, here=wt)
    choice = {"name": "coldStart", "mode": "launch"}
    plan = check_mod.steps(wt, str(found.config), choice, check_mod.RECORD, 5,
                           wt / ".echolot/out/before.json", False)
    check("collect, analyze and compare", [s["id"] for s in plan] == ["collect", "analyze", "compare"], plan)
    parser = build_parser()
    for step in plan:
        argv = [a for a in step["argv"][3:] if isinstance(a, str)]
        check(f"{step['id']} names no config: the worktree finds the main checkout's itself",
              "-c" not in argv and "-c" not in step["shown"].split(), step)
        if step["id"] == "analyze":
            argv.insert(1, "x.perfetto-trace")
        ran = project_mod.resolve(parser.parse_args(argv), here=wt)
        check(f"{step['id']} runs as the worktree's, on the main checkout's config",
              (ran.folder, ran.config, ran.found) == (wt, main_tree / "echolot.yml", "main"), ran)
    glob = next(a for a in plan[1]["argv"] if isinstance(a, dict))["glob"]
    check("and analyze reads the traces from the worktree's .echolot, where collect writes them",
          Path(glob).parent == wt / ".echolot" / "traces", glob)
    (wt / "echolot.yml").write_text(CONFIG, encoding="utf-8")
    own = check_mod.steps(wt, str(wt / "echolot.yml"), choice, check_mod.RECORD, 5, None, False)
    check("a worktree with a config of its own still names it with -c",
          all("-c" in step["argv"] for step in own), own)
