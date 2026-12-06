"""The map of `echolot/` that an agent reads first, held to the package.

`echolot/MAP.md` gives every module and package of `echolot/` one line, so
that the module a change belongs in is found without opening the others. A
module added without a line is one the map hides, and a line left behind
after a rename sends a reader to a file that is gone. Both are read out of
the folder here, along with the links and headings the map names.
"""

from __future__ import annotations

import re
from pathlib import Path

from tests.test_docs import _anchors, _unfenced

ROOT = Path(__file__).resolve().parent.parent
PACKAGE = ROOT / "echolot"
MAP = PACKAGE / "MAP.md"
# One line of the map: "- [`name.py`](name.py) — ..." or "- [`name/`](name/) — ...".
ENTRY = re.compile(r"^- \[`([A-Za-z0-9_]+(?:\.py|/))`\]\(\1\) — \S", re.M)


def _entries() -> list[str]:
    return ENTRY.findall(MAP.read_text(encoding="utf-8"))


def _in_the_package() -> set[str]:
    modules = {path.name for path in PACKAGE.glob("*.py")}
    packages = {f"{path.name}/" for path in PACKAGE.iterdir()
                if path.is_dir() and not path.name.startswith(("_", "."))}
    return modules | packages


def test_every_module_and_package_has_a_line():
    missing = sorted(_in_the_package() - set(_entries()))
    assert not missing, (
        f"echolot/MAP.md has no line for {', '.join(missing)}: add one under the "
        "group it belongs to, close to the first line of its docstring")


def test_every_line_names_a_module_or_package_that_is_there():
    gone = sorted(set(_entries()) - _in_the_package())
    assert not gone, f"echolot/MAP.md names what echolot/ does not have: {', '.join(gone)}"


def test_each_one_has_one_line():
    entries = _entries()
    twice = sorted({name for name in entries if entries.count(name) > 1})
    assert not twice, f"echolot/MAP.md lists more than once: {', '.join(twice)}"


def test_every_link_and_heading_the_map_names_is_there():
    missing = []
    for target in re.findall(r"\]\(([^)\s]+)\)", _unfenced(MAP)):
        name, _, fragment = target.partition("#")
        page = (MAP.parent / name).resolve()
        if not page.exists():
            missing.append(target)
        elif fragment and page.suffix == ".md" and fragment not in _anchors(page):
            missing.append(target)
    assert not missing, f"echolot/MAP.md names what the tree does not have: {', '.join(missing)}"


def test_agents_md_sends_an_agent_to_it():
    assert "](echolot/MAP.md)" in (ROOT / "AGENTS.md").read_text(encoding="utf-8")
